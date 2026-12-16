"use client";

import { useMemo, useState } from "react";

import { formatAge, formatUtc } from "@/lib/format";

import styles from "./charts.module.css";

export type ValueFormat = "usd" | "percent" | "seconds";

function formatValue(format: ValueFormat, value: number): string {
  if (format === "seconds") return formatAge(value);
  if (format === "percent") return `${(value * 100).toFixed(1)}%`;
  if (Math.abs(value) >= 1_000_000) return `$${(value / 1_000_000).toFixed(1)}M`;
  if (Math.abs(value) >= 1_000) return `$${(value / 1_000).toFixed(0)}K`;
  return `$${Math.round(value)}`;
}

function formatAxis(format: ValueFormat, value: number): string {
  if (format === "percent") return `${Math.round(value * 100)}%`;
  if (format === "usd") {
    if (Math.abs(value) < 0.005) return "$0.00";
    if (Math.abs(value) < 10) {
      const text = Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      return value < 0 ? `-$${text}` : `$${text}`;
    }
    // Keep fractional thousands visible so nearby ticks do not collapse to the same label.
    if (Math.abs(value) >= 1_000 && Math.abs(value) < 1_000_000) {
      const thousands = value / 1_000;
      const text = Math.abs(thousands).toLocaleString("en-US", {
        minimumFractionDigits: Number.isInteger(thousands) ? 0 : 1,
        maximumFractionDigits: 1,
      });
      return thousands < 0 ? `-$${text}K` : `$${text}K`;
    }
  }
  return formatValue(format, value);
}

export interface ChartPoint {
  /** ISO timestamp for the tooltip. */
  at: string;
  label: string;
  value: number;
  display: string;
}

interface SeriesChartProps {
  title: string;
  unit: string;
  points: ChartPoint[];
  emptyText: string;
  format: ValueFormat;
  /** Plain label under the time axis, for example "Observation time (UTC)". */
  xLabel?: string;
  /** Signed series get a zero line and green/red by final direction. */
  signed?: boolean;
  /** False inside the overview panel, where the panel already supplies the surface. */
  framed?: boolean;
}

function niceTicks(min: number, max: number, count: number): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return [min, max];
  const span = max - min;
  const step0 = span / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const norm = step0 / mag;
  const step = (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag;
  const ticks: number[] = [];
  for (let v = Math.ceil(min / step) * step; v <= max; v += step) ticks.push(v);
  return ticks.length >= 2 ? ticks : [min, max];
}

export function SeriesChart({ title, unit, points, emptyText, format, xLabel, signed = false, framed = true }: SeriesChartProps) {
  const [active, setActive] = useState<number | null>(null);
  const W = 640;
  const H = 240;
  const padL = 58;
  const padR = 14;
  const padT = 14;
  const padB = xLabel ? 50 : 34;

  const geom = useMemo(() => {
    if (points.length < 2) return null;
    const values = points.map((p) => p.value);
    let min = Math.min(...values);
    let max = Math.max(...values);
    if (signed) {
      min = Math.min(min, 0);
      max = Math.max(max, 0);
    }
    if (min === max) {
      min -= Math.abs(min) * 0.1 || 1;
      max += Math.abs(max) * 0.1 || 1;
    }
    const pad = (max - min) * 0.08;
    min -= pad;
    max += pad;
    const x = (i: number) => padL + (i / (points.length - 1)) * (W - padL - padR);
    const y = (v: number) => padT + (1 - (v - min) / (max - min)) * (H - padT - padB);
    const line = points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(" ");
    const area = `${line} L${x(points.length - 1).toFixed(1)},${(H - padB).toFixed(1)} L${x(0).toFixed(1)},${(H - padB).toFixed(1)} Z`;
    return { min, max, x, y, line, area, ticks: niceTicks(min, max, 4) };
  }, [points, signed, padB]);

  if (!geom) {
    return (
      <div className={`${styles.empty} ${framed ? "" : styles.unframed}`}>
        <p className={styles.emptyTitle}>{title}</p>
        <p>{emptyText}</p>
      </div>
    );
  }

  const activePoint = active !== null ? points[active] : null;
  const last = points[points.length - 1]!;
  const stroke = signed ? (last.value >= 0 ? "var(--accent)" : "var(--red)") : "var(--accent)";
  const yAt = (v: number) => padT + (1 - (v - geom.min) / (geom.max - geom.min)) * (H - padT - padB);
  const xAt = (i: number) => padL + (i / (points.length - 1)) * (W - padL - padR);

  return (
    <div className={`${styles.chart} ${framed ? "" : styles.unframed}`}>
      <div className={styles.chartHead}>
        <h3 className={styles.chartTitle}>{title}</h3>
        <span className={styles.unit}>{unit}</span>
      </div>
      <div className={styles.plotWrap}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`${title}. ${activePoint ? `${activePoint.label}: ${activePoint.display} at ${formatUtc(activePoint.at)}.` : `${points.length} measured points.`} Hover or focus a point for exact values.`}
          className={styles.svg}
          onMouseLeave={() => setActive(null)}
        >
          {geom.ticks.map((tick) => (
            <g key={tick}>
              <line x1={padL} x2={W - padR} y1={yAt(tick)} y2={yAt(tick)} className={styles.gridLine} />
              <text x={padL - 8} y={yAt(tick) + 4} textAnchor="end" className={styles.axisText}>
                {formatAxis(format, tick)}
              </text>
            </g>
          ))}
          {signed && geom.min < 0 && geom.max > 0 ? (
            <line x1={padL} x2={W - padR} y1={yAt(0)} y2={yAt(0)} className={styles.zeroLine} />
          ) : null}
          <path d={geom.area} className={styles.area} />
          <path d={geom.line} fill="none" stroke={stroke} strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
          {points.map((point, i) => (
            <g key={`${point.at}-${i}`}>
              <circle
                cx={xAt(i)}
                cy={yAt(point.value)}
                r={active === i ? 6 : 3.5}
                fill={active === i ? "var(--ink)" : stroke}
                stroke="var(--bg)"
                strokeWidth="1.5"
                className={styles.point}
                tabIndex={0}
                role="button"
                aria-label={`${point.label}: ${point.display} at ${formatUtc(point.at)}`}
                onMouseEnter={() => setActive(i)}
                onFocus={() => setActive(i)}
                onBlur={() => setActive(null)}
              />
            </g>
          ))}
          <text x={padL} y={xLabel ? H - 26 : H - 10} className={styles.axisText}>
            {formatUtc(points[0]!.at)}
          </text>
          <text x={W - padR} y={xLabel ? H - 26 : H - 10} textAnchor="end" className={styles.axisText}>
            {formatUtc(last.at)}
          </text>
          {xLabel ? (
            <text x={(padL + W - padR) / 2} y={H - 6} textAnchor="middle" className={styles.axisText}>
              {xLabel}
            </text>
          ) : null}
        </svg>
        {activePoint ? (
          <div className={styles.tooltip} role="status" aria-live="polite">
            <strong>{activePoint.display}</strong>
            <span>
              {activePoint.label} · {formatUtc(activePoint.at)}
            </span>
          </div>
        ) : null}
      </div>
      <ol className={styles.pointList} aria-label="Measured points">
        {points.map((point, i) => (
          <li key={`${point.at}-list-${i}`}>
            <button
              type="button"
              className={`${styles.pointButton} ${active === i ? styles.pointButtonActive : ""}`}
              onMouseEnter={() => setActive(i)}
              onFocus={() => setActive(i)}
              onBlur={() => setActive(null)}
              aria-label={`Show ${point.label}, ${point.display}, ${formatUtc(point.at)}`}
            >
              <span>{point.label}</span>
              <span className={styles.pointValue}>{point.display}</span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

interface BarChartProps {
  title: string;
  unit: string;
  points: ChartPoint[];
  emptyText: string;
  format: ValueFormat;
  framed?: boolean;
}

export function BarChart({ title, unit, points, emptyText, format, framed = true }: BarChartProps) {
  const [active, setActive] = useState<number | null>(null);
  const W = 640;
  const H = 240;
  const padL = 58;
  const padR = 14;
  const padT = 14;
  const padB = 34;

  const geom = useMemo(() => {
    if (points.length === 0) return null;
    const max = Math.max(...points.map((p) => p.value)) || 1;
    const slot = (W - padL - padR) / points.length;
    const barW = Math.min(90, slot * 0.62);
    const ticks = niceTicks(0, max, 4);
    return { max, slot, barW, ticks };
  }, [points]);

  if (!geom) {
    return (
      <div className={`${styles.empty} ${framed ? "" : styles.unframed}`}>
        <p className={styles.emptyTitle}>{title}</p>
        <p>{emptyText}</p>
      </div>
    );
  }

  const yAt = (v: number) => padT + (1 - v / geom.max) * (H - padT - padB);
  const activePoint = active !== null ? points[active] : null;
  const zeroY = H - padB;

  return (
    <div className={`${styles.chart} ${framed ? "" : styles.unframed}`}>
      <div className={styles.chartHead}>
        <h3 className={styles.chartTitle}>{title}</h3>
        <span className={styles.unit}>{unit}</span>
      </div>
      <div className={styles.plotWrap}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`${title}. ${points.length} measured bars.`}
          className={styles.svg}
          onMouseLeave={() => setActive(null)}
        >
          {geom.ticks.map((tick) => (
            <g key={tick}>
              <line x1={padL} x2={W - padR} y1={yAt(tick)} y2={yAt(tick)} className={styles.gridLine} />
              <text x={padL - 8} y={yAt(tick) + 4} textAnchor="end" className={styles.axisText}>
                {formatAxis(format, tick)}
              </text>
            </g>
          ))}
          <line x1={padL} x2={W - padR} y1={zeroY} y2={zeroY} className={styles.zeroLine} />
          {points.map((point, i) => {
            const cx = padL + geom.slot * i + geom.slot / 2;
            const top = yAt(point.value);
            return (
              <g key={`${point.at}-${i}`}>
                <rect
                  x={cx - geom.barW / 2}
                  y={top}
                  width={geom.barW}
                  height={Math.max(zeroY - top, 1)}
                  rx="3"
                  fill={active === i ? "var(--ink)" : "var(--accent)"}
                  opacity={active === i ? 1 : 0.85}
                  className={styles.bar}
                  tabIndex={0}
                  role="button"
                  aria-label={`${point.label}: ${point.display} at ${formatUtc(point.at)}`}
                  onMouseEnter={() => setActive(i)}
                  onFocus={() => setActive(i)}
                  onBlur={() => setActive(null)}
                />
                <text x={cx} y={zeroY + 16} textAnchor="middle" className={styles.axisText}>
                  {point.label}
                </text>
              </g>
            );
          })}
        </svg>
        {activePoint ? (
          <div className={styles.tooltip} role="status" aria-live="polite">
            <strong>{activePoint.display}</strong>
            <span>
              {activePoint.label} · {formatUtc(activePoint.at)}
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
}

interface BulletScaleProps {
  title: string;
  unit: string;
  value: number | null;
  valueDisplay: string;
  p25: number | null;
  p50: number | null;
  p75: number | null;
  p90: number | null;
  min: number | null;
  max: number | null;
  format: ValueFormat;
  emptyText?: string;
  framed?: boolean;
}

export function BulletScale({
  title,
  unit,
  value,
  valueDisplay,
  p25,
  p50,
  p75,
  p90,
  min,
  max,
  format,
  emptyText,
  framed = true,
}: BulletScaleProps) {
  if (value === null || min === null || max === null) {
    return (
      <div className={`${styles.empty} ${framed ? "" : styles.unframed}`}>
        <p className={styles.emptyTitle}>{title}</p>
        <p>{emptyText ?? "No measured range is available, so no comparison scale is drawn."}</p>
      </div>
    );
  }
  const span = max - min;
  const pos = span <= 0 ? 0.5 : Math.min(1, Math.max(0, (value - min) / span));
  const at = (v: number | null) => (v === null || span <= 0 ? null : `${Math.min(1, Math.max(0, (v - min) / span)) * 100}%`);
  const rows: Array<{ label: string; v: number | null }> = [
    { label: "Lowest peer", v: min },
    { label: "Median peer", v: p50 },
    { label: "This token", v: value },
    { label: "Highest peer", v: max },
  ];
  return (
    <figure className={`${styles.bullet} ${framed ? "" : styles.unframed}`}>
      <div className={styles.chartHead}>
        <h3 className={styles.chartTitle}>{title}</h3>
        <span className={styles.unit}>{unit}</span>
      </div>
      <div
        className={styles.bulletTrack}
        role="meter"
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={value}
        aria-label={`${title}: this token ${valueDisplay}; peer range ${formatValue(format, min)} to ${formatValue(format, max)}`}
        title={`This token ${valueDisplay}. Peers from ${formatValue(format, min)} to ${formatValue(format, max)}.`}
      >
        {at(p25) !== null && at(p75) !== null ? (
          <span
            className={styles.bulletBand}
            style={{ left: at(p25) ?? "0%", width: `calc(${at(p75)} - ${at(p25)})` }}
          />
        ) : null}
        {at(p50) ? <span className={styles.bulletMid} style={{ left: at(p50) ?? "50%" }} /> : null}
        <span className={styles.bulletMarker} style={{ left: `${pos * 100}%` }} title={`This token: ${valueDisplay}`} />
      </div>
      <div className={styles.bulletAxis}>
        <span>{formatValue(format, min)}</span>
        <span>Band p25–p75 · line peer median</span>
        <span>{formatValue(format, max)}</span>
      </div>
      <ul className={styles.bulletRows}>
        {rows.map((row) => (
          <li key={row.label}>
            <span>{row.label}</span>
            <span className={styles.num}>{row.v === null ? "—" : formatValue(format, row.v)}</span>
          </li>
        ))}
        {p90 !== null ? (
          <li>
            <span>90th percentile peer</span>
            <span className={styles.num}>{formatValue(format, p90)}</span>
          </li>
        ) : null}
      </ul>
    </figure>
  );
}

interface SplitBarProps {
  label: string;
  leftLabel: string;
  rightLabel: string;
  leftValue: number | null;
  rightValue: number | null;
  leftShare: number | null;
}

export function SplitBar({ label, leftLabel, rightLabel, leftValue, rightValue, leftShare }: SplitBarProps) {
  const share = leftShare ?? (leftValue !== null && rightValue !== null && leftValue + rightValue > 0 ? leftValue / (leftValue + rightValue) : null);
  if (share === null) {
    return (
      <div className={styles.empty}>
        <p className={styles.emptyTitle}>{label}</p>
        <p>No buy/sell split was recorded for this window.</p>
      </div>
    );
  }
  const leftPct = Math.round(share * 1000) / 10;
  return (
    <div>
      <div className={styles.splitHead}>
        <span>
          {leftLabel} <strong className={styles.num}>{leftValue === null ? "—" : leftValue.toLocaleString("en-US")}</strong>
        </span>
        <span className={styles.splitTitle}>{label}</span>
        <span>
          {rightLabel} <strong className={styles.num}>{rightValue === null ? "—" : rightValue.toLocaleString("en-US")}</strong>
        </span>
      </div>
      <div
        className={styles.splitTrack}
        role="img"
        aria-label={`${label}: ${leftLabel} ${leftPct}%, ${rightLabel} ${100 - leftPct}%`}
        title={`${leftLabel} ${leftPct}% · ${rightLabel} ${100 - leftPct}%`}
      >
        <span className={styles.splitLeft} style={{ width: `${leftPct}%` }} />
        <span className={styles.splitMid} />
        <span className={styles.splitRight} />
      </div>
      <div className={styles.splitAxis}>
        <span>{leftPct}%</span>
        <span>{Math.round((100 - leftPct) * 10) / 10}%</span>
      </div>
    </div>
  );
}

interface DropBarProps {
  title: string;
  unit: string;
  peakDisplay: string;
  troughDisplay: string;
  fallDisplay: string;
  /** Signed drawdown ratio, for example -0.8 for an 80% fall. */
  ratio: number;
  framed?: boolean;
}

export function DropBar({ title, unit, peakDisplay, troughDisplay, fallDisplay, ratio, framed = true }: DropBarProps) {
  const fall = Math.min(1, Math.max(0, Math.abs(ratio)));
  const remainPct = Math.max(0, (1 - fall) * 100);
  return (
    <div
      className={`${styles.findingVisual} ${framed ? "" : styles.unframed}`}
      tabIndex={0}
      role="img"
      aria-label={`${title}: from peak ${peakDisplay} to trough ${troughDisplay}, a fall of ${fallDisplay}.`}
      title={`Peak ${peakDisplay} → trough ${troughDisplay} (${fallDisplay})`}
    >
      <div className={styles.chartHead}>
        <h3 className={styles.chartTitle}>{title}</h3>
        <span className={styles.unit}>{unit}</span>
      </div>
      <div className={styles.dropTrack} aria-hidden="true">
        <span className={styles.dropFill} style={{ height: `${remainPct}%` }} />
      </div>
      <div className={styles.dropLabels}>
        <span>
          <span className={styles.dropTag}>Peak</span>
          <span className={styles.num}>{peakDisplay}</span>
        </span>
        <span>
          <span className={styles.dropTag}>Trough</span>
          <span className={styles.num}>{troughDisplay}</span>
        </span>
      </div>
      <p className={styles.visualNote}>
        Price fell <strong className={styles.num}>{fallDisplay}</strong> from the highest close to the lowest close.
      </p>
    </div>
  );
}

interface TimeMarkerProps {
  title: string;
  unit: string;
  valueSeconds: number;
  valueDisplay: string;
  windowSeconds: number;
  peakAt: string | null;
  framed?: boolean;
}

export function TimeMarker({ title, unit, valueSeconds, valueDisplay, windowSeconds, peakAt, framed = true }: TimeMarkerProps) {
  const position = Math.min(1, Math.max(0, valueSeconds / windowSeconds)) * 100;
  return (
    <div
      className={`${styles.findingVisual} ${framed ? "" : styles.unframed}`}
      tabIndex={0}
      role="img"
      aria-label={`${title}: ${valueDisplay} after launch${peakAt ? ` at ${formatUtc(peakAt)}` : ""}.`}
      title={`Highest close ${valueDisplay} after launch${peakAt ? ` at ${formatUtc(peakAt)}` : ""}`}
    >
      <div className={styles.chartHead}>
        <h3 className={styles.chartTitle}>{title}</h3>
        <span className={styles.unit}>{unit}</span>
      </div>
      <div className={styles.timeTrack} aria-hidden="true">
        <span className={styles.timeMarker} style={{ left: `${position}%` }} />
      </div>
      <div className={styles.timeAxis} aria-hidden="true">
        <span>Launch</span>
        <span>Day 1</span>
        <span>Day 7</span>
      </div>
      <p className={styles.visualNote}>
        Highest close <strong className={styles.num}>{valueDisplay}</strong> after launch
        {peakAt ? ` at ${formatUtc(peakAt)}` : ""}. The scale spans the first seven days.
      </p>
    </div>
  );
}

interface DeltaBarProps {
  title: string;
  unit: string;
  value: number;
  display: string;
  at: string | null;
  framed?: boolean;
}

export function DeltaBar({ title, unit, value, display, at, framed = true }: DeltaBarProps) {
  const width = Math.min(50, Math.max(3, Math.abs(value) * 50));
  const positive = value >= 0;
  return (
    <div
      className={`${styles.findingVisual} ${framed ? "" : styles.unframed}`}
      tabIndex={0}
      role="img"
      aria-label={`${title}: ${display}${at ? ` at ${formatUtc(at)}` : ""}.`}
      title={`${title}: ${display}${at ? ` at ${formatUtc(at)}` : ""}`}
    >
      <div className={styles.chartHead}>
        <h3 className={styles.chartTitle}>{title}</h3>
        <span className={styles.unit}>{unit}</span>
      </div>
      <div className={styles.deltaTrack} aria-hidden="true">
        <span className={styles.deltaZero} />
        <span
          className={positive ? styles.deltaPos : styles.deltaNeg}
          style={positive ? { left: "50%", width: `${width}%` } : { right: "50%", width: `${width}%` }}
        />
      </div>
      <div className={styles.dropLabels} aria-hidden="true">
        <span>Below launch open</span>
        <span>Above launch open</span>
      </div>
      <p className={styles.visualNote}>
        <strong className={styles.num}>{display}</strong> from the launch-hour open{at ? ` at ${formatUtc(at)}` : ""}.
      </p>
    </div>
  );
}

interface ShareBarProps {
  title: string;
  unit: string;
  share: number;
  shareDisplay: string;
  leftLabel: string;
  rightLabel: string;
  framed?: boolean;
}

export function ShareBar({ title, unit, share, shareDisplay, leftLabel, rightLabel, framed = true }: ShareBarProps) {
  const pct = Math.min(100, Math.max(0, share * 100));
  return (
    <div
      className={`${styles.findingVisual} ${framed ? "" : styles.unframed}`}
      tabIndex={0}
      role="img"
      aria-label={`${title}: ${shareDisplay}`}
      title={`${title}: ${shareDisplay}`}
    >
      <div className={styles.chartHead}>
        <h3 className={styles.chartTitle}>{title}</h3>
        <span className={styles.unit}>{unit}</span>
      </div>
      <div className={styles.shareTrack} aria-hidden="true">
        <span className={styles.shareFill} style={{ width: `${pct}%` }} />
      </div>
      <div className={styles.dropLabels} aria-hidden="true">
        <span>{leftLabel}</span>
        <span>{rightLabel}</span>
      </div>
      <p className={styles.visualNote}>
        Measured share: <strong className={styles.num}>{shareDisplay}</strong>.
      </p>
    </div>
  );
}
