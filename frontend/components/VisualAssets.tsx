/**
 * Purposeful inline SVG diagrams for the homepage, drawn in the paper palette
 * (ink, paper, koi green) so they read as printed plates beside the copy.
 */

export function PoolDiagram() {
  return (
    <svg viewBox="0 0 340 150" role="img" aria-label="Diagram: many pools for one mint, with the earliest canonical pool marked" className="viz">
      <rect x="118" y="8" width="104" height="26" rx="5" fill="var(--surface)" stroke="var(--line-strong)" />
      <text x="170" y="25" textAnchor="middle" fill="var(--ink)" fontSize="12" fontWeight="700">One mint</text>
      <line x1="170" y1="34" x2="170" y2="52" stroke="var(--line-strong)" strokeWidth="1.5" />
      <line x1="70" y1="52" x2="270" y2="52" stroke="var(--line-strong)" strokeWidth="1.5" />
      <line x1="58" y1="52" x2="58" y2="70" stroke="var(--line-strong)" strokeWidth="1.5" />
      <line x1="170" y1="52" x2="170" y2="70" stroke="var(--line-strong)" strokeWidth="1.5" />
      <line x1="282" y1="52" x2="282" y2="70" stroke="var(--line-strong)" strokeWidth="1.5" />
      <rect x="10" y="70" width="96" height="34" rx="6" fill="var(--accent)" />
      <text x="58" y="91" textAnchor="middle" fill="var(--accent-ink)" fontSize="12" fontWeight="700">Earliest pool</text>
      <rect x="122" y="70" width="96" height="34" rx="6" fill="var(--surface)" stroke="var(--line-strong)" />
      <text x="170" y="91" textAnchor="middle" fill="var(--muted)" fontSize="12" fontWeight="600">Sibling pool</text>
      <rect x="234" y="70" width="96" height="34" rx="6" fill="var(--surface)" stroke="var(--line-strong)" />
      <text x="282" y="91" textAnchor="middle" fill="var(--muted)" fontSize="12" fontWeight="600">Later pool</text>
      <text x="58" y="126" textAnchor="middle" fill="var(--muted)" fontSize="11">Canonical — measured</text>
      <text x="282" y="126" textAnchor="middle" fill="var(--muted)" fontSize="11">Never folded in</text>
      <path d="M58 104 L58 116" stroke="var(--accent)" strokeWidth="2" />
      <path d="M282 104 L282 116" stroke="var(--line-strong)" strokeWidth="2" />
    </svg>
  );
}

export function ClockDiagram() {
  return (
    <svg viewBox="0 0 340 150" role="img" aria-label="Diagram: price measured at 1 hour, 6 hours, 24 hours and 7 days from the launch-hour open" className="viz">
      <line x1="24" y1="72" x2="316" y2="72" stroke="var(--line-strong)" strokeWidth="2" />
      <circle cx="34" cy="72" r="8" fill="var(--accent)" />
      <text x="34" y="98" textAnchor="middle" fill="var(--ink)" fontSize="11" fontWeight="700">Launch</text>
      <text x="34" y="112" textAnchor="middle" fill="var(--muted)" fontSize="10">hour open</text>
      {[
        { x: 118, top: "1h", sub: "close" },
        { x: 186, top: "6h", sub: "close" },
        { x: 254, top: "24h", sub: "close" },
        { x: 308, top: "7d", sub: "close" },
      ].map((m) => (
        <g key={m.top}>
          <circle cx={m.x} cy="72" r="5" fill="var(--ink)" />
          <line x1={m.x} y1="58" x2={m.x} y2="66" stroke="var(--accent)" strokeWidth="2" />
          <text x={m.x} y="48" textAnchor="middle" fill="var(--ink)" fontSize="13" fontWeight="700">{m.top}</text>
          <text x={m.x} y="96" textAnchor="middle" fill="var(--muted)" fontSize="10">{m.sub}</text>
        </g>
      ))}
      <text x="170" y="135" textAnchor="middle" fill="var(--muted)" fontSize="11">Same open, four fixed horizons. Open horizons stay missing, not zero.</text>
    </svg>
  );
}

export function VolumeDiagram() {
  const bars = [92, 70, 54, 40, 30, 22];
  return (
    <svg viewBox="0 0 340 150" role="img" aria-label="Diagram: trading volume fading over days after launch" className="viz">
      {bars.map((h, i) => (
        <rect key={i} x={36 + i * 48} y={118 - h} width="30" height={h} rx="3" fill={i === 0 ? "var(--accent)" : "var(--line-strong)"} />
      ))}
      <line x1="24" y1="118" x2="326" y2="118" stroke="var(--ink)" strokeWidth="1.5" />
      <text x="36" y="136" fill="var(--muted)" fontSize="11">Day 1</text>
      <text x="276" y="136" fill="var(--muted)" fontSize="11">Day 7</text>
      <text x="170" y="24" textAnchor="middle" fill="var(--ink)" fontSize="12" fontWeight="700">Day 7 volume ÷ day 1 volume</text>
    </svg>
  );
}

export function CohortDiagram() {
  return (
    <svg viewBox="0 0 340 150" role="img" aria-label="Diagram: this token marked against the range of comparable launches, with a median line" className="viz">
      <rect x="30" y="62" width="280" height="16" rx="8" fill="var(--elevated)" stroke="var(--line)" />
      <rect x="92" y="62" width="150" height="16" rx="8" fill="#a9b3a0" />
      <line x1="167" y1="54" x2="167" y2="86" stroke="var(--ink)" strokeWidth="2" />
      <rect x="270" y="50" width="5" height="40" rx="2.5" fill="var(--accent)" />
      <text x="30" y="48" fill="var(--muted)" fontSize="11">Lowest peer</text>
      <text x="310" y="48" textAnchor="end" fill="var(--muted)" fontSize="11">Highest peer</text>
      <text x="167" y="104" textAnchor="middle" fill="var(--muted)" fontSize="11">Band: middle half · line: median</text>
      <text x="272" y="104" textAnchor="middle" fill="var(--accent)" fontSize="11" fontWeight="700">This token</text>
    </svg>
  );
}
