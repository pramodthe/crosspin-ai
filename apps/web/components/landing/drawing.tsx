/**
 * The drawing sheets the landing page's pictures are built from: sheet A-101
 * (ground floor plan) and sheet S-501 (lintel schedule) of the made-up demo
 * house, drawn as a drafter draws them, with clean red markups on top.
 *
 * The paper stays white and the linework dark in every theme, because it is a
 * drawing. Each sheet is an SVG with a viewBox, so it scales to its box; pass
 * `viewBox` to show a crop.
 */
import type { ReactNode } from "react";

/**
 * Keep sheet and tag numbers ("S-501", "A-101") on one line by wrapping each
 * in a no-wrap span. (A non-breaking hyphen would do it too, but Inter's
 * Latin subset lacks that glyph, so it would show in a fallback font.)
 *
 * Args:
 *     text: Copy that may mention sheet numbers, e.g. "Lintel L3 on S-501".
 *
 * Returns:
 *     The text as React children, sheet numbers wrapped.
 */
export function keepWhole(text: string): ReactNode {
  const parts = text.split(/(\b[A-Z]{1,2}-\d+\b)/g);
  if (parts.length === 1) return text;
  return parts.map((part, i) =>
    i % 2 === 1 ? (
      <span key={i} className="whitespace-nowrap">
        {part}
      </span>
    ) : (
      part
    ),
  );
}

/** Linework on paper. */
export const LINE = "#1f2937";
/** Dimensions, notes and the sheet frame's labels. */
export const DIM = "#4b5563";
/** Gridlines. */
export const GRID = "#9ca3af";
/** Markups on drawings (the `markup` token; fixed here because the paper is fixed). */
export const MARKUP = "#E11D48";

const DRAWING_FONT = '"Helvetica Neue", Arial, sans-serif';

/**
 * Return a scalloped outline (a drafter's revision cloud) around a box, as SVG path data.
 *
 * Args:
 *     x0: Left edge, e.g. 118.
 *     y0: Top edge.
 *     x1: Right edge.
 *     y1: Bottom edge.
 *     bump: The width of one scallop, e.g. 14.
 *
 * Returns:
 *     A closed path running clockwise from the top-left corner.
 */
export function cloudPath(x0: number, y0: number, x1: number, y1: number, bump = 14): string {
  const nx = Math.max(2, Math.round((x1 - x0) / bump));
  const ny = Math.max(2, Math.round((y1 - y0) / bump));
  const dx = (x1 - x0) / nx;
  const dy = (y1 - y0) / ny;
  const arc = (r: number, ex: number, ey: number) => `a${r.toFixed(2)} ${r.toFixed(2)} 0 0 1 ${ex.toFixed(2)} ${ey.toFixed(2)}`;
  return [
    `M${x0} ${y0}`,
    ...Array.from({ length: nx }, () => arc(dx / 2, dx, 0)),
    ...Array.from({ length: ny }, () => arc(dy / 2, 0, dy)),
    ...Array.from({ length: nx }, () => arc(dx / 2, -dx, 0)),
    ...Array.from({ length: ny }, () => arc(dy / 2, 0, -dy)),
    "Z",
  ].join(" ");
}

/** A gridline bubble: a circle with the grid's name. */
function GridBubble({ x, y, label, r = 9 }: { x: number; y: number; label: string; r?: number }) {
  return (
    <g>
      <circle cx={x} cy={y} r={r} fill="#fff" stroke={LINE} strokeWidth="0.8" />
      <text x={x} y={y + 3.4} textAnchor="middle" fontSize={r * 1.05} fill={LINE}>
        {label}
      </text>
    </g>
  );
}

/** A horizontal dimension string: ticks at each x, the value between each pair above the line. */
function DimString({ xs, y, labels }: { xs: number[]; y: number; labels: string[] }) {
  return (
    <g>
      <path d={`M${xs[0] - 5} ${y}H${xs[xs.length - 1] + 5}`} stroke={DIM} strokeWidth="0.7" />
      {xs.map((x) => (
        <g key={x}>
          <path d={`M${x} ${y - 5}V${y + 8}`} stroke={DIM} strokeWidth="0.7" />
          <path d={`M${x - 3} ${y + 3}l6 -6`} stroke={DIM} strokeWidth="1" />
        </g>
      ))}
      {labels.map((label, i) => (
        <text key={`${label}-${i}`} x={(xs[i] + xs[i + 1]) / 2} y={y - 4} textAnchor="middle" fontSize="9" fill={DIM}>
          {label}
        </text>
      ))}
    </g>
  );
}

/** A window tag: a hexagon with the mark, e.g. "W3". */
function WindowTag({ x, y, label }: { x: number; y: number; label: string }) {
  return (
    <g>
      <path d={`M${x - 14} ${y}l7 -9h14l7 9 -7 9h-14z`} fill="#fff" stroke={LINE} strokeWidth="0.8" />
      <text x={x} y={y + 3.2} textAnchor="middle" fontSize="9" fill={LINE}>
        {label}
      </text>
    </g>
  );
}

/** A door tag: a circle with the mark, e.g. "D4". */
function DoorTag({ x, y, label }: { x: number; y: number; label: string }) {
  return (
    <g>
      <circle cx={x} cy={y} r="9" fill="#fff" stroke={LINE} strokeWidth="0.8" />
      <text x={x} y={y + 3.2} textAnchor="middle" fontSize="8.5" fill={LINE}>
        {label}
      </text>
    </g>
  );
}

/** A markup's number, in a small red circle at its corner. */
export function MarkupNumber({ x, y, n }: { x: number; y: number; n: number }) {
  return (
    <g>
      <circle cx={x} cy={y} r="8" fill={MARKUP} />
      <text x={x} y={y + 3.2} textAnchor="middle" fontSize="9" fontWeight="700" fill="#fff">
        {n}
      </text>
    </g>
  );
}

/**
 * The sheet's frame: border, zone numbers and letters, title block and notes,
 * in a 720 x 500 box.
 */
function SheetFrame({ number, title, rev, notes, children }: { number: string; title: string; rev: string; notes: string[]; children: ReactNode }) {
  const zonesX = 6;
  const zonesY = 4;
  const zoneW = 664 / zonesX;
  const zoneH = 452 / zonesY;
  return (
    <>
      <rect width="720" height="500" fill="#fff" />
      <rect x="28" y="24" width="664" height="452" stroke={LINE} strokeWidth="0.9" fill="none" />
      <g fontSize="9" fill={DIM} textAnchor="middle">
        {Array.from({ length: zonesX }, (_, i) => (
          <g key={`x${i}`}>
            {i > 0 ? <path d={`M${28 + i * zoneW} 24v8M${28 + i * zoneW} 476v-8`} stroke={LINE} strokeWidth="0.8" /> : null}
            <text x={28 + (i + 0.5) * zoneW} y="17">
              {zonesX - i}
            </text>
            <text x={28 + (i + 0.5) * zoneW} y="491">
              {zonesX - i}
            </text>
          </g>
        ))}
        {Array.from({ length: zonesY }, (_, i) => (
          <g key={`y${i}`}>
            {i > 0 ? <path d={`M28 ${24 + i * zoneH}h8M692 ${24 + i * zoneH}h-8`} stroke={LINE} strokeWidth="0.8" /> : null}
            <text x="14" y={24 + (i + 0.5) * zoneH + 3}>
              {"DCBA"[i]}
            </text>
            <text x="706" y={24 + (i + 0.5) * zoneH + 3}>
              {"DCBA"[i]}
            </text>
          </g>
        ))}
      </g>

      {children}

      {/* notes, bottom left */}
      <g fontSize="7" fill={LINE} letterSpacing="0.2">
        <text x="44" y="416" fontWeight="700">
          NOTES:
        </text>
        {notes.map((n, i) => (
          <text key={n} x="44" y={428 + i * 10}>
            {`${i + 1}. ${n}`}
          </text>
        ))}
      </g>

      {/* title block, bottom right */}
      <g stroke={LINE} strokeWidth="0.7" fill="none">
        <rect x="512" y="400" width="180" height="76" />
        <path d="M512 420H692M512 446H692M612 446V476M652 446V476" />
      </g>
      <g fill={LINE} letterSpacing="0.3">
        <text x="520" y="413" fontSize="7.5">
          12 EXAMPLE STREET, SAMPLETON
        </text>
        <text x="520" y="437" fontSize="9.5" fontWeight="700">
          {title}
        </text>
        <text x="520" y="456" fontSize="6.5" fill={DIM}>
          DWG NO.
        </text>
        <text x="520" y="470" fontSize="13" fontWeight="700">
          {number}
        </text>
        <text x="618" y="456" fontSize="6.5" fill={DIM}>
          SCALE
        </text>
        <text x="618" y="470" fontSize="9">
          1:100
        </text>
        <text x="658" y="456" fontSize="6.5" fill={DIM}>
          REV
        </text>
        <text x="658" y="470" fontSize="11" fontWeight="700">
          {rev}
        </text>
      </g>
    </>
  );
}

export interface PlanSheetProps {
  /** Crop, as an SVG viewBox in the 720 x 500 sheet, e.g. "60 40 420 300". */
  viewBox?: string;
  /** Red markups to draw. */
  marks?: ("w3" | "d4" | "dims" | "notes")[];
  /** Number the markups (1, 2, ...) in the order given. */
  numbered?: boolean;
  className?: string;
}

/** Sheet A-101, ground floor plan, revision B: two bedrooms, a bath and the living room. */
export function PlanSheet({ viewBox = "0 0 720 500", marks = [], numbered = false, className }: PlanSheetProps) {
  const wall = "#111827";
  return (
    <svg aria-hidden="true" viewBox={viewBox} preserveAspectRatio="xMidYMid slice" className={className} fill="none" fontFamily={DRAWING_FONT}>
      <SheetFrame
        number="A-101"
        title="GROUND FLOOR PLAN"
        rev="B"
        notes={["ALL DIMENSIONS IN MILLIMETRES.", "DO NOT SCALE FROM THIS DRAWING.", "WINDOW SIZES TO SCHEDULE ON A-601."]}
      >
        {/* gridlines and bubbles */}
        <g stroke={GRID} strokeWidth="0.7" strokeDasharray="12 3 2 3">
          <path d="M110 56V372M330 56V372M560 56V372M76 110H600M76 340H600" />
        </g>
        <GridBubble x={110} y={44} label="1" />
        <GridBubble x={330} y={44} label="2" />
        <GridBubble x={560} y={44} label="3" />
        <GridBubble x={64} y={110} label="A" />
        <GridBubble x={64} y={340} label="B" />

        {/* dimension strings above the plan; the planted error: the parts add up to 8910, not 9000 */}
        <DimString xs={[110, 160, 250, 330, 560]} y={84} labels={["1000", "1800", "1600", "4510"]} />
        <DimString xs={[110, 560]} y={68} labels={["9000"]} />

        {/* external walls, with openings for W3, W2, W1 and the front door */}
        <g fill={wall}>
          <rect x="106" y="106" width="54" height="8" />
          <rect x="250" y="106" width="170" height="8" />
          <rect x="480" y="106" width="84" height="8" />
          <rect x="106" y="336" width="274" height="8" />
          <rect x="420" y="336" width="144" height="8" />
          <rect x="106" y="106" width="8" height="74" />
          <rect x="106" y="230" width="8" height="114" />
          <rect x="556" y="106" width="8" height="238" />
        </g>
        {/* windows: frame lines in the openings */}
        <g stroke={LINE} strokeWidth="0.7">
          <path d="M160 106H250M160 110H250M160 114H250M160 106V114M250 106V114" />
          <path d="M420 106H480M420 110H480M420 114H480M420 106V114M480 106V114" />
          <path d="M106 180V230M110 180V230M114 180V230" />
        </g>
        {/* internal walls */}
        <g fill={wall}>
          <rect x="328" y="114" width="4" height="156" />
          <rect x="328" y="306" width="4" height="30" />
          <rect x="114" y="228" width="86" height="4" />
          <rect x="236" y="228" width="92" height="4" />
        </g>
        {/* doors: leaf and swing */}
        <g stroke={LINE} strokeWidth="0.8">
          <path d="M332 270H368" />
          <path d="M368 270A36 36 0 0 1 332 306" strokeDasharray="3 2.5" />
          <path d="M236 232V268" />
          <path d="M236 268A36 36 0 0 1 200 232" strokeDasharray="3 2.5" />
          <path d="M420 344V380" />
          <path d="M420 380A40 40 0 0 1 380 344" strokeDasharray="3 2.5" />
        </g>
        {/* bath fixtures */}
        <g stroke={LINE} strokeWidth="0.7">
          <rect x="122" y="292" width="58" height="34" rx="6" />
          <rect x="270" y="296" width="44" height="30" rx="3" />
          <circle cx="292" cy="311" r="7" />
        </g>
        {/* kitchen bench along the right wall */}
        <g stroke={LINE} strokeWidth="0.7">
          <path d="M528 150V300M548 150V300M528 150H548M528 300H548" />
          <rect x="532" y="196" width="12" height="20" rx="2" />
        </g>

        <WindowTag x={205} y={140} label="W3" />
        <WindowTag x={450} y={140} label="W2" />
        <DoorTag x={360} y={292} label="D4" />

        <g fontSize="8.5" letterSpacing="1" fill={DIM} textAnchor="middle">
          <text x="220" y="176">
            BED 2
          </text>
          <text x="220" y="188" fontSize="7" letterSpacing="0.4">
            11.6 m²
          </text>
          <text x="220" y="282">
            BATH
          </text>
          <text x="440" y="220">
            LIVING
          </text>
          <text x="440" y="232" fontSize="7" letterSpacing="0.4">
            31.2 m²
          </text>
        </g>

        {/* markups */}
        {marks.map((m, i) => {
          const n = numbered ? i + 1 : null;
          if (m === "w3")
            return (
              <g key={m}>
                <rect x="150" y="72" width="110" height="84" stroke={MARKUP} strokeWidth="2" />
                {n ? <MarkupNumber x={260} y={72} n={n} /> : null}
              </g>
            );
          if (m === "d4")
            return (
              <g key={m}>
                <path d={cloudPath(320, 256, 392, 318, 12)} stroke={MARKUP} strokeWidth="1.8" strokeLinejoin="round" />
                {n ? <MarkupNumber x={392} y={256} n={n} /> : null}
              </g>
            );
          if (m === "dims")
            return (
              <g key={m}>
                <rect x="96" y="54" width="478" height="40" stroke={MARKUP} strokeWidth="2" />
                {n ? <MarkupNumber x={574} y={54} n={n} /> : null}
              </g>
            );
          return (
            <g key={m}>
              <rect x="38" y="404" width="190" height="56" stroke={MARKUP} strokeWidth="2" />
              {n ? <MarkupNumber x={228} y={404} n={n} /> : null}
            </g>
          );
        })}
      </SheetFrame>
    </svg>
  );
}

const LINTELS: [string, string, string, string][] = [
  ["L1", "900", "140 x 45 MGP10", "150"],
  ["L2", "1200", "190 x 45 MGP10", "150"],
  ["L3", "1200", "190 x 45 MGP10", "150"],
  ["L4", "2400", "240 x 63 LVL", "200"],
  ["L5", "3000", "300 x 63 LVL", "200"],
];

/** Sheet S-501, lintel schedule and a typical lintel detail, revision A. */
export function ScheduleSheet({ viewBox = "0 0 720 500", markL3 = false, className }: { viewBox?: string; markL3?: boolean; className?: string }) {
  const tx = 318;
  const ty = 70;
  const colX = [0, 64, 140, 278, 356];
  const rowH = 32;
  return (
    <svg aria-hidden="true" viewBox={viewBox} preserveAspectRatio="xMidYMid slice" className={className} fill="none" fontFamily={DRAWING_FONT}>
      <SheetFrame number="S-501" title="LINTEL SCHEDULE AND DETAILS" rev="A" notes={["LINTELS TO AS 1684.2.", "BEARING EACH END AS SCHEDULED.", "CHECK OPENINGS ON SITE BEFORE ORDERING."]}>
        {/* typical lintel detail */}
        <g stroke={LINE} strokeWidth="0.8">
          <rect x="70" y="110" width="190" height="26" />
          <path d="M70 136V300M260 136V300M54 300H276" />
          <path d="M70 110L86 136M92 110L108 136M114 110L130 136M136 110L152 136M158 110L174 136M180 110L196 136M202 110L218 136M224 110L240 136M246 110L260 132" strokeWidth="0.5" />
          <rect x="54" y="136" width="16" height="164" />
          <rect x="260" y="136" width="16" height="164" />
          <path d="M54 92V110H276V92" strokeWidth="0.6" />
        </g>
        <DimString xs={[70, 260]} y={84} labels={["OPENING"]} />
        <g fill={DIM} fontSize="8">
          <text x="165" y="324" textAnchor="middle" fontWeight="700" fill={LINE} letterSpacing="0.6">
            TYPICAL LINTEL DETAIL
          </text>
          <text x="165" y="336" textAnchor="middle">
            SCALE 1:20
          </text>
        </g>

        {/* bearing detail */}
        <g stroke={LINE} strokeWidth="0.8">
          <rect x="330" y="300" width="150" height="20" />
          <rect x="396" y="320" width="18" height="62" />
          <path d="M330 300L346 320M350 300L366 320M370 300L386 320M390 300L406 320M410 300L426 320M430 300L446 320M450 300L466 320" strokeWidth="0.5" />
        </g>
        <DimString xs={[396, 480]} y={292} labels={["150"]} />
        <g fill={DIM} fontSize="8">
          <text x="405" y="396" textAnchor="middle" fontWeight="700" fill={LINE} letterSpacing="0.6">
            BEARING DETAIL
          </text>
        </g>

        {/* the schedule */}
        <text x={tx} y={ty - 10} fontSize="9" fontWeight="700" fill={LINE} letterSpacing="0.6">
          LINTEL SCHEDULE
        </text>
        <g stroke={LINE} strokeWidth="0.7">
          <rect x={tx} y={ty} width={colX[4]} height={rowH * (LINTELS.length + 1)} />
          {LINTELS.map((_, i) => (
            <path key={i} d={`M${tx} ${ty + rowH * (i + 1)}h${colX[4]}`} />
          ))}
          {colX.slice(1, 4).map((x) => (
            <path key={x} d={`M${tx + x} ${ty}v${rowH * (LINTELS.length + 1)}`} />
          ))}
        </g>
        <g fontSize="9.5" fill={LINE}>
          {["MARK", "OPENING", "SIZE", "BEARING"].map((h, i) => (
            <text key={h} x={tx + colX[i] + 9} y={ty + 20} fontWeight="700" letterSpacing="0.4">
              {h}
            </text>
          ))}
          {LINTELS.map((row, r) =>
            row.map((cell, c) => (
              <text key={`${r}-${c}`} x={tx + colX[c] + 9} y={ty + rowH * (r + 1) + 20}>
                {cell}
              </text>
            )),
          )}
        </g>
        {markL3 ? <rect x={tx - 6} y={ty + rowH * 3 - 4} width={colX[4] + 12} height={rowH + 8} stroke={MARKUP} strokeWidth="2" /> : null}
      </SheetFrame>
    </svg>
  );
}
