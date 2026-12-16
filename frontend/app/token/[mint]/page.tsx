import type { Metadata } from "next";
import Link from "next/link";

import { CohortPanel } from "@/components/CohortPanel";
import { DataAttribution } from "@/components/DataAttribution";
import { FlowWindowPicker } from "@/components/ChartPanels";
import {
  BarChart,
  BulletScale,
  DeltaBar,
  DropBar,
  SeriesChart,
  ShareBar,
  SplitBar,
  TimeMarker,
  type ChartPoint,
} from "@/components/charts";
import { MetricTile } from "@/components/MetricTile";
import { StatusBadge } from "@/components/StatusBadge";
import { Tooltip } from "@/components/Tooltip";
import {
  ApiError,
  getToken,
  getTokenBenchmarks,
  getTokenMetrics,
  resolveToken,
  type Benchmarks,
  type CrossPoolBlock,
  type CrossPoolWindow,
  type FlowBlock,
  type Metric,
  type OutcomesBlock,
  type TokenDetail,
  type TokenMetrics,
} from "@/lib/api";
import { describeLevel, formatAge, formatCount, formatPercent, formatUsd, formatUtc, isValidMint, shortAddress } from "@/lib/format";
import {
  crossPoolInterpretation,
  crossWindowLabel,
  drawdownInterpretation,
  flowInterpretation,
  inactivityInterpretation,
  keyFindings,
  outcomeInterpretation,
  priceInterpretation,
  rangeInterpretation,
  timeToPeakInterpretation,
  volatilityInterpretation,
  volumeInterpretation,
  type Finding,
} from "@/lib/interpret";

import styles from "./token.module.css";

export const revalidate = 60;

interface PageProps {
  params: Promise<{ mint: string }>;
}

const HORIZON_KEYS = ["1h", "6h", "24h", "7d"] as const;
const HORIZON_LABEL: Record<string, string> = {
  "1h": "1 hour",
  "6h": "6 hours",
  "24h": "24 hours",
  "7d": "7 days",
};
const FLOW_LABEL: Record<string, string> = {
  h24: "24 hours",
  h6: "6 hours",
  h1: "1 hour",
  m30: "30 minutes",
  m15: "15 minutes",
  m5: "5 minutes",
};

interface MetricRow {
  label: string;
  metric: Metric;
}

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { mint } = await params;
  return { title: shortAddress(mint, 4, 4) };
}

function NotObserved({ mint, invalid }: { mint: string; invalid?: boolean }) {
  return (
    <main className={`shell ${styles.state}`}>
      <h1 className={styles.stateTitle}>
        {invalid ? "That is not a Solana mint address." : "Rigzy has not observed this mint."}
      </h1>
      <p className={styles.stateBody}>
        {invalid
          ? "A mint is 32 to 44 base58 characters. It never contains 0, O, I or l."
          : "Rigzy tried on-demand discovery for this mint and the provider returned no usable launch pool. Nothing is fabricated to fill the page."}
      </p>
      <p className={`mono ${styles.stateMint}`}>{mint}</p>
      <Link className={styles.back} href="/">
        Search another mint
      </Link>
    </main>
  );
}

function ResolveFailure({ mint, message }: { mint: string; message: string }) {
  return (
    <main className={`shell ${styles.state}`} role="alert">
      <h1 className={styles.stateTitle}>On-demand discovery did not complete.</h1>
      <p className={styles.stateBody}>{message}</p>
      <p className={`mono ${styles.stateMint}`}>{mint}</p>
      <div className={styles.stateActions}>
        <Link className={styles.stateButton} href={`/token/${mint}`}>
          Try again
        </Link>
        <Link className={styles.back} href="/">
          Back to search
        </Link>
      </div>
    </main>
  );
}

function ReadFailure({ mint }: { mint: string }) {
  return (
    <main className={`shell ${styles.state}`} role="alert">
      <h1 className={styles.stateTitle}>The launch data could not be read.</h1>
      <p className={styles.stateBody}>
        The API did not answer, or it returned an error. This page is not showing an empty result:
        nothing was invented to replace it.
      </p>
      <p className={`mono ${styles.stateMint}`}>{mint}</p>
      <div className={styles.stateActions}>
        <Link className={styles.stateButton} href={`/token/${mint}`}>
          Try again
        </Link>
        <Link className={styles.back} href="/">
          Back to search
        </Link>
      </div>
      <p className={styles.stateHint}>If the API is still starting, this page will work once it answers.</p>
    </main>
  );
}

const usd = (value: number | null) => formatUsd(value, 0);
const usdFull = (value: number | null) => formatUsd(value);
const shareText = (value: number | null) => formatPercent(value);

function priceText(value: number | null): string {
  if (value === null) return "—";
  if (Math.abs(value) < 0.01) {
    return `$${value.toFixed(8).replace(/0+$/, "").replace(/\.$/, "")}`;
  }
  return formatUsd(value);
}

function outcomeValueDisplay(unit: string, value: number | null): string {
  if (value === null) return "—";
  if (unit === "seconds") return formatAge(value);
  return `${(value * 100).toFixed(1)}%`;
}

function listLabels(labels: string[]): string {
  if (labels.length === 0) return "";
  if (labels.length === 1) return labels[0]!;
  return `${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]!}`;
}

function statusReason(rows: MetricRow[]): string {
  const seen: string[] = [];
  for (const row of rows) {
    const note = row.metric.note
      ? `${row.metric.note.charAt(0).toUpperCase()}${row.metric.note.slice(1)}`
      : "";
    const text = `${row.metric.status_text}${note ? ` — ${note}` : ""}`;
    if (!seen.includes(text)) seen.push(text);
  }
  return seen.join("; ");
}

function Reading({ children }: { children: React.ReactNode }) {
  return <p className={styles.reading}>{children}</p>;
}

function SectionHead({ id, title, lead }: { id: string; title: string; lead: string }) {
  return (
    <div className={styles.sectionHead}>
      <h2 id={id}>{title}</h2>
      <p>{lead}</p>
    </div>
  );
}

function RawDetails({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <details className={styles.rawDetails}>
      <summary className={styles.rawSummary}>{title}</summary>
      <div className={styles.rawBody}>{children}</div>
    </details>
  );
}

function MetricStatusTable({ rows }: { rows: MetricRow[] }) {
  return (
    <div className={styles.tableWrap}>
      <table className={`${styles.table} ${styles.compactTable}`}>
        <thead>
          <tr>
            <th scope="col">Measure</th>
            <th scope="col">Status</th>
            <th scope="col">Status text</th>
            <th scope="col">Note</th>
            <th scope="col">Retrieved</th>
            <th scope="col">Computed</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.label}>
              <td>{row.label}</td>
              <td>
                <StatusBadge status={row.metric.status} />
              </td>
              <td>{row.metric.status_text}</td>
              <td>{row.metric.note ?? "—"}</td>
              <td className="mono">{formatUtc(row.metric.retrieved_at)}</td>
              <td className="mono">{formatUtc(row.metric.computed_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function pickCrossHead(block: CrossPoolBlock): CrossPoolWindow | null {
  return block.windows.h24 ?? block.windows.h6 ?? block.windows.h1 ?? Object.values(block.windows)[0] ?? null;
}

function crossHistoryPoints(head: CrossPoolWindow): ChartPoint[] {
  const win = crossWindowLabel(head.window);
  return head.history
    .flatMap((point) =>
      point.volume_usd === null
        ? []
        : [
            {
              at: point.observed_at,
              label: `${win} rolling volume`,
              value: point.volume_usd,
              display: usdFull(point.volume_usd),
            },
          ],
    )
    .sort((a, b) => new Date(a.at).getTime() - new Date(b.at).getTime());
}

function crossPoolBars(head: CrossPoolWindow): ChartPoint[] {
  return head.pools
    .flatMap((pool) =>
      pool.volume_usd === null || pool.volume_usd <= 0
        ? []
        : [
            {
              at: head.observed_at,
              label: `${shortAddress(pool.address, 4, 4)}${pool.is_canonical ? " (launch)" : ""}`,
              value: pool.volume_usd,
              display: usdFull(pool.volume_usd),
            },
          ],
    )
    .slice(0, 8);
}

interface VisualData {
  metrics: TokenMetrics;
  flow: FlowBlock | null;
  outcomes: OutcomesBlock;
  benchmarks: Benchmarks;
  pricePoints: ChartPoint[];
  volumePoints: ChartPoint[];
  poolBars: ChartPoint[];
}

function FindingVisual({ finding, data }: { finding: Finding; data: VisualData }) {
  const { metrics, flow, outcomes, benchmarks, pricePoints, volumePoints, poolBars } = data;
  switch (finding.key) {
    case "volume_decay":
      return (
        <BarChart
          title="Trading volume by day since launch"
          unit="USD volume · launch pool"
          points={volumePoints}
          emptyText="Day 1 and day 7 volumes are not both stored, so no decay ratio can be measured."
          format="usd"
          framed={false}
        />
      );
    case "max_drawdown": {
      const block = metrics.max_drawdown;
      const drawdownMetric = block.metric;
      if (drawdownMetric.status !== "COMPUTED") return null;
      return (
        <DropBar
          title="Fall from highest close to lowest close"
          unit="First week"
          peakDisplay={priceText(block.peak)}
          troughDisplay={priceText(block.trough)}
          fallDisplay={drawdownMetric.display}
          ratio={drawdownMetric.value}
          framed={false}
        />
      );
    }
    case "time_to_peak": {
      const block = metrics.time_to_peak;
      const peakMetric = block.metric;
      if (peakMetric.status !== "COMPUTED") return null;
      return (
        <TimeMarker
          title="When the highest close happened"
          unit="Time after launch"
          valueSeconds={peakMetric.value}
          valueDisplay={peakMetric.display}
          windowSeconds={7 * 86400}
          peakAt={block.peak_at}
          framed={false}
        />
      );
    }
    case "price": {
      if (pricePoints.length >= 2) {
        return (
          <SeriesChart
            title="Price change at each closed horizon"
            unit="Change from launch-hour open (%)"
            points={pricePoints}
            emptyText="No computed price horizon is available to draw."
            format="percent"
            signed
            framed={false}
          />
        );
      }
      const p24 = metrics.price_change.horizons["24h"];
      if (p24 && p24.status === "COMPUTED") {
        return (
          <DeltaBar
            title="Price at 24 hours"
            unit="Change from launch-hour open"
            value={p24.value}
            display={p24.display}
            at={p24.bucket_at}
            framed={false}
          />
        );
      }
      return null;
    }
    case "flow": {
      const h24 = flow?.windows.h24;
      if (!h24) return null;
      return (
        <SplitBar
          label="24-hour buys vs sells"
          leftLabel="Buys"
          rightLabel="Sells"
          leftValue={h24.buys}
          rightValue={h24.sells}
          leftShare={h24.buy_share}
        />
      );
    }
    case "outcome": {
      const entry = outcomes.benchmarks.find((item) => `outcome:${item.key}` === finding.sourceKey);
      if (!entry) return null;
      return (
        <BulletScale
          title={`${entry.label} — this token vs comparable launches`}
          unit={entry.unit === "seconds" ? "Time after launch" : "Percent"}
          value={entry.value}
          valueDisplay={outcomeValueDisplay(entry.unit, entry.value)}
          p25={entry.p25}
          p50={entry.p50}
          p75={entry.p75}
          p90={entry.p90}
          min={entry.min_value}
          max={entry.max_value}
          format={entry.unit === "seconds" ? "seconds" : "percent"}
          framed={false}
        />
      );
    }
    case "cohort": {
      const slot = benchmarks.horizons.find((item) => `cohort:${item.horizon}` === finding.sourceKey);
      return slot ? <CohortPanel slots={[slot]} /> : null;
    }
    case "inactivity": {
      const block = metrics.inactivity_24h;
      const observed = block.observed_buckets ?? 0;
      const zero = block.zero_buckets ?? 0;
      return (
        <ShareBar
          title="Quiet hours in the first 24 hours"
          unit="Share of observed hours with zero volume"
          share={observed > 0 ? zero / observed : 0}
          shareDisplay={block.metric.display ?? "not measured"}
          leftLabel={`${zero} quiet hours`}
          rightLabel={`${Math.max(observed - zero, 0)} active hours`}
          framed={false}
        />
      );
    }
    case "cross_pool":
      return (
        <BarChart
          title="Cross-pool volume by pool at the latest observation"
          unit="USD · rolling window total"
          points={poolBars}
          emptyText="No pool reported a positive volume at the latest observation."
          format="usd"
          framed={false}
        />
      );
    default:
      return null;
  }
}

function Identity({ detail }: { detail: TokenDetail }) {
  const { token, canonical_pool: pool, pools } = detail;
  const confidence = token.identity_confidence;
  const confidenceTip =
    confidence === "HIGH"
      ? "High confidence: the full eligible pool list was read, and the earliest pool was selected without rejected records."
      : confidence === "MEDIUM"
        ? "Medium confidence: the pool list hit the provider page cap, and the chosen launch pool was on the first page with no rejected records."
        : confidence === "LOW"
          ? "Low confidence: the launch pool could not be confirmed cleanly, so it is treated as provisional."
          : "Identity confidence is not recorded for this token.";

  return (
    <header className={styles.identity}>
      <div className={styles.identityTop}>
        <div>
          <div className={styles.titleLine}>
            <h1 className={styles.symbol}>{token.name ?? token.symbol ?? "Unnamed token"}</h1>
            {token.symbol ? <span className={styles.ticker}>{token.symbol}</span> : null}
          </div>
          <p className={styles.identityMeta}>
            <span className={`mono ${styles.mint}`} title={token.mint}>
              {shortAddress(token.mint, 6, 6)}
            </span>
            <span className={styles.metaSep} aria-hidden="true">/</span>
            <span>{pool ? `${pool.dex} · ${pool.quote_class}${pool.quote_symbol ? ` (${pool.quote_symbol})` : ""}` : "DEX unresolved"}</span>
          </p>
          <DataAttribution className={styles.identityCredit} />
        </div>
        <div className={styles.statusRow} aria-label="Token status">
          <Tooltip align="start" label="Observing: Rigzy keeps this token in scheduled collection and adds new observations as they arrive.">
            <StatusBadge status={token.state} label={token.state.toLowerCase()} />
          </Tooltip>
          {confidence ? (
            <Tooltip align="start" label={confidenceTip}>
              <StatusBadge
                status={confidence === "HIGH" ? "COMPUTED" : "INSUFFICIENT_WINDOW"}
                label={`confidence ${confidence.toLowerCase()}`}
              />
            </Tooltip>
          ) : null}
          {!detail.history.complete ? (
            <Tooltip align="end" label="Incomplete history: one or more source series or pool pages are missing. Missing values stay unavailable and are not treated as zero.">
              <StatusBadge status="GAP" label="incomplete history" />
            </Tooltip>
          ) : null}
        </div>
      </div>
      <dl className={styles.facts}>
        <div>
          <dt>Launched</dt>
          <dd className="mono">{formatUtc(token.launch_at)}</dd>
        </div>
        <div>
          <dt>Age</dt>
          <dd>{formatAge(token.age_seconds)}</dd>
        </div>
        <div>
          <dt>DEX</dt>
          <dd>{pool?.dex ?? "unresolved"}</dd>
        </div>
        <div>
          <dt>Quote asset</dt>
          <dd>{pool ? `${pool.quote_class}${pool.quote_symbol ? ` (${pool.quote_symbol})` : ""}` : "—"}</dd>
        </div>
        <div>
          <dt>Known pools</dt>
          <dd>{formatCount(pools.total)}</dd>
        </div>
      </dl>
    </header>
  );
}

function Overview({
  findings,
  data,
  detail,
  metrics,
  crossHead,
}: {
  findings: Finding[];
  data: VisualData;
  detail: TokenDetail;
  metrics: TokenMetrics;
  crossHead: CrossPoolWindow | null;
}) {
  const { token, history } = detail;
  const tokenAt = detail.freshness.last_observed_at ?? token.last_observed_at;
  const coreRows: MetricRow[] = [
    { label: "Volume decay, day 1 to day 7", metric: metrics.volume_decay.metric },
    { label: "Inactivity, first 24 hours", metric: metrics.inactivity_24h.metric },
    { label: "First-day range", metric: metrics.intraday_range.metric },
    { label: "Hourly volatility", metric: metrics.volatility.metric },
    { label: "Maximum drawdown, first week", metric: metrics.max_drawdown.metric },
    { label: "Time to peak, first week", metric: metrics.time_to_peak.metric },
    ...HORIZON_KEYS.map((key) => ({
      label: `Price change, ${HORIZON_LABEL[key]}`,
      metric: metrics.price_change.horizons[key]!,
    })),
  ];
  const unavailable = coreRows.filter((row) => row.metric.status !== "COMPUTED");

  const flow = detail.flow;
  const h24 = flow?.windows.h24;
  const trades = h24 && h24.buys !== null && h24.sells !== null ? h24.buys + h24.sells : null;
  const crossWin = crossHead ? crossWindowLabel(crossHead.window) : "24-hour";
  const coveragePct =
    crossHead && crossHead.pools_total > 0
      ? Math.min(100, (crossHead.pools_observed / crossHead.pools_total) * 100)
      : 0;

  return (
    <section className={styles.overview} aria-labelledby="overview">
      <div className={styles.overviewHead}>
        <div>
          <h2 id="overview">Launch overview</h2>
          <p>
            Measured launch-window signals and latest observations, kept on separate clocks.
            Missing values are labelled, not estimated.
          </p>
        </div>
        <div className={styles.overviewMeta}>
          <span className={styles.overviewMetaLabel}>Latest token observation</span>
          <span className={`mono ${styles.overviewMetaTime}`}>{formatUtc(tokenAt)}</span>
        </div>
      </div>

      <div className={styles.blockHead}>
        <h3>Key findings</h3>
        <p>The strongest measured signals for this launch, in order of relevance.</p>
      </div>
      {findings.length === 0 ? (
        <p className={styles.sectionEmpty}>
          No measured finding can be stated yet. The sections below show each status and reason;
          nothing is estimated to fill the gap.
        </p>
      ) : (
        <ol className={styles.findingGrid}>
          {findings.map((finding) => (
            <li key={`${finding.key}-${finding.sourceKey ?? ""}`} className={styles.findingCol}>
              <h3 className={styles.findingTitle}>{finding.title}</h3>
              <p className={styles.findingValue}>{finding.value}</p>
              <div className={styles.findingVisual}>
                <FindingVisual finding={finding} data={data} />
              </div>
              <p className={styles.findingInterpretation}>{finding.interpretation}</p>
            </li>
          ))}
        </ol>
      )}

      <div className={styles.observationBand}>
        <div className={styles.blockHead}>
          <h3>Latest observation</h3>
          <p>Current rolling windows. These are separate from the fixed launch-window measurements above.</p>
        </div>
        <div className={styles.bandGrid}>
          <div className={styles.bandCol}>
            <h4>Launch pool flow</h4>
            {flow?.available && h24 ? (
              <>
                <dl className={styles.metricStrip}>
                  <div>
                    <dt>24-hour flow volume</dt>
                    <dd>{usdFull(h24.volume_usd)}</dd>
                  </div>
                  <div>
                    <dt>Trades, 24 hours</dt>
                    <dd>{trades === null ? "—" : formatCount(trades)}</dd>
                  </div>
                  <div>
                    <dt>Unique traders</dt>
                    <dd>{h24.unique_traders === null ? "—" : formatCount(h24.unique_traders)}</dd>
                  </div>
                </dl>
                <SplitBar
                  label="24-hour buys vs sells"
                  leftLabel="Buys"
                  rightLabel="Sells"
                  leftValue={h24.buys}
                  rightValue={h24.sells}
                  leftShare={h24.buy_share}
                />
                <p className={styles.bandNote}>
                  Rolling 24-hour window on the launch pool at{" "}
                  <span className="mono">{formatUtc(flow.observed_at)}</span>.
                </p>
              </>
            ) : (
              <p className={styles.bandNote}>No stored flow observation is available yet.</p>
            )}
            <a className={styles.jumpLink} href="#flow">
              Trading flow details
            </a>
          </div>

          <div className={styles.bandCol}>
            <h4>Across all observed pools</h4>
            {crossHead ? (
              <>
                <dl className={styles.metricStrip}>
                  <div>
                    <dt>Rolling {crossWin} volume</dt>
                    <dd>{usdFull(crossHead.volume_usd)}</dd>
                  </div>
                  <div>
                    <dt>Pools contributing</dt>
                    <dd>
                      {crossHead.pools_observed} / {crossHead.pools_total}
                    </dd>
                  </div>
                  <div>
                    <dt>Largest pool share</dt>
                    <dd>{shareText(crossHead.largest_pool_share)}</dd>
                  </div>
                </dl>
                <div
                  className={styles.coverageTrack}
                  role="img"
                  aria-label={`${crossHead.pools_observed} of ${crossHead.pools_total} known pools contributed to the latest cross-pool observation`}
                >
                  <span style={{ width: `${coveragePct}%` }} />
                </div>
                <p className={styles.bandNote}>
                  {crossHead.complete
                    ? `All ${crossHead.pools_total} known pools contributed.`
                    : `Coverage is incomplete, so this total is not token-wide. ${crossHead.pools_observed} of ${crossHead.pools_total} known pools contributed at `}
                  {crossHead.complete ? " Observed at " : ""}
                  <span className="mono">{formatUtc(crossHead.observed_at)}</span>.
                </p>
              </>
            ) : (
              <p className={styles.bandNote}>No stored cross-pool observation is available yet.</p>
            )}
            <a className={styles.jumpLink} href="#cross-pool">
              Cross-pool activity details
            </a>
          </div>
        </div>
      </div>

      {unavailable.length > 0 ? (
        <div className={styles.unavailable} id="unavailable">
          <div className={styles.unavailableHead}>
            <StatusBadge status="UNAVAILABLE" label="not measured" />
            <p>
              <strong>
                {unavailable.length} launch-window {unavailable.length === 1 ? "measure is" : "measures are"} not measured.
              </strong>{" "}
              {statusReason(unavailable)}. A missing value is not zero.
            </p>
          </div>
          <ul className={styles.unavailableList} aria-label="Unavailable measures">
            {unavailable.map((row) => (
              <li key={row.label}>
                <span>{row.label}</span>
                <StatusBadge status={row.metric.status} />
              </li>
            ))}
          </ul>
          <details className={styles.inlineDetails}>
            <summary>Individual statuses and timestamps</summary>
            <MetricStatusTable rows={unavailable} />
          </details>
        </div>
      ) : null}

      {!history.complete ? (
        <p className={styles.historyNote}>
          History is marked incomplete ({history.reasons.length}{" "}
          {history.reasons.length === 1 ? "reason" : "reasons"}). Missing candles stay gaps, not flat
          moves. Details are in Technical details.
        </p>
      ) : null}
    </section>
  );
}

function PricePerformanceSection({
  metrics,
  pricePoints,
  findingKeys,
}: {
  metrics: TokenMetrics;
  pricePoints: ChartPoint[];
  findingKeys: Set<string>;
}) {
  const rows: MetricRow[] = HORIZON_KEYS.flatMap((key) => {
    const metric = metrics.price_change.horizons[key];
    return metric ? [{ label: HORIZON_LABEL[key] ?? key, metric }] : [];
  });
  const computed = rows.filter((row) => row.metric.status === "COMPUTED");
  const unavailable = rows.filter((row) => row.metric.status !== "COMPUTED");
  const readings = priceInterpretation(metrics);
  const singleComputedRow = computed.length === 1 ? computed[0] : null;
  const singleComputed = singleComputedRow?.metric ?? null;

  const pathRows: Array<{ key: string; label: string; value: string; text: string }> = [];
  if (metrics.max_drawdown.metric.status === "COMPUTED") {
    pathRows.push({
      key: "max_drawdown",
      label: "Maximum drawdown, first week",
      value: metrics.max_drawdown.metric.display,
      text: findingKeys.has("max_drawdown") ? "" : drawdownInterpretation(metrics),
    });
  }
  if (metrics.time_to_peak.metric.status === "COMPUTED") {
    pathRows.push({
      key: "time_to_peak",
      label: "Time to peak, first week",
      value: metrics.time_to_peak.metric.display,
      text: findingKeys.has("time_to_peak") ? "" : timeToPeakInterpretation(metrics),
    });
  }
  if (metrics.intraday_range.metric.status === "COMPUTED") {
    pathRows.push({
      key: "range",
      label: "First-day range",
      value: metrics.intraday_range.metric.display,
      text: findingKeys.has("range") ? "" : rangeInterpretation(metrics),
    });
  }
  if (metrics.volatility.metric.status === "COMPUTED") {
    pathRows.push({
      key: "volatility",
      label: "Hourly volatility, first day",
      value: metrics.volatility.metric.display,
      text: findingKeys.has("volatility") ? "" : volatilityInterpretation(metrics),
    });
  }
  const pathUnavailable = [
    metrics.intraday_range.metric.status !== "COMPUTED" ? "first-day range" : null,
    metrics.volatility.metric.status !== "COMPUTED" ? "hourly volatility" : null,
  ].filter((value): value is string => Boolean(value));

  return (
    <section className={`${styles.section} ${styles.sectionRule}`} aria-labelledby="performance">
      <SectionHead
        id="performance"
        title="Price performance"
        lead="Change from the launch-hour open, then the shape of the price path. These are fixed launch-window measurements, not current quotes."
      />
      <div className={styles.subBlock}>
        <div className={styles.subHead}>
          <h3>Change from launch-hour open</h3>
          <span>Closed horizons only · percent</span>
        </div>
        {computed.length >= 2 ? (
          <SeriesChart
            title="Price change at each closed horizon"
            unit="Change from launch-hour open (%)"
            points={pricePoints}
            emptyText="No horizon is measured for this token."
            format="percent"
            signed
          />
        ) : singleComputed && singleComputed.status === "COMPUTED" ? (
          <DeltaBar
            title={`Price change at ${singleComputedRow?.label.toLowerCase() ?? "horizon"}`}
            unit="Change from launch-hour open"
            value={singleComputed.value}
            display={singleComputed.display}
            at={singleComputed.bucket_at}
          />
        ) : (
          <p className={styles.sectionEmpty}>
            No price horizon is measured.{" "}
            {unavailable.length > 0
              ? `${listLabels(unavailable.map((row) => row.label.toLowerCase()))} ${unavailable.length === 1 ? "is" : "are"} not measured.`
              : ""}{" "}
            <a href="#unavailable">See statuses and timestamps</a>.
          </p>
        )}
        {readings.length > 0 ? (
          <ul className={styles.readingList}>
            {readings.map((line) => (
              <li key={line.slice(0, 48)}>{line}</li>
            ))}
          </ul>
        ) : null}
      </div>

      <div className={styles.subBlock}>
        <div className={styles.subHead}>
          <h3>Path shape</h3>
          <span>First 24 hours for range and volatility · up to 7 days for drawdown and peak</span>
        </div>
        {pathRows.length > 0 ? (
          <dl className={styles.insightRows}>
            {pathRows.map((row) => (
              <div key={row.key} className={styles.insightRow}>
                <dt>{row.label}</dt>
                <dd className={styles.insightValue}>{row.value}</dd>
                {row.text ? <dd className={styles.insightText}>{row.text}</dd> : null}
              </div>
            ))}
          </dl>
        ) : (
          <p className={styles.sectionEmpty}>
            No path-shape measure is available. <a href="#unavailable">See statuses and timestamps</a>.
          </p>
        )}
        {pathRows.length > 0 && pathUnavailable.length > 0 ? (
          <p className={styles.sectionNote}>
            Not measured: {listLabels(pathUnavailable)}. <a href="#unavailable">See statuses and timestamps</a>.
          </p>
        ) : null}
      </div>
    </section>
  );
}

function VolumeSection({
  metrics,
  launchTs,
  volumePoints,
  findingKeys,
}: {
  metrics: TokenMetrics;
  launchTs: number;
  volumePoints: ChartPoint[];
  findingKeys: Set<string>;
}) {
  const inactivity = metrics.inactivity_24h;
  const observed = inactivity.observed_buckets ?? 0;
  const zero = inactivity.zero_buckets ?? 0;

  return (
    <section className={`${styles.section} ${styles.sectionRule}`} aria-labelledby="behaviour">
      <SectionHead
        id="behaviour"
        title="Volume and activity"
        lead="Measured on the canonical launch pool. Day 0 is partial by construction and never enters the decay ratio."
      />
      <div className={styles.subBlock}>
        <div className={styles.subHead}>
          <h3>Trading volume by day since launch</h3>
          <span>USD volume · day 0 partial, excluded from ratio</span>
        </div>
        {metrics.volume_decay.metric.status === "COMPUTED" ? (
          <>
            <BarChart
              title="Trading volume by day since launch"
              unit="USD volume · launch pool"
              points={volumePoints}
              emptyText="Day 1 and day 7 volumes are not both stored, so no decay ratio can be measured."
              format="usd"
            />
            {!findingKeys.has("volume_decay") ? <Reading>{volumeInterpretation(metrics, launchTs)}</Reading> : null}
          </>
        ) : (
          <p className={styles.sectionEmpty}>
            Volume decay is not measured. <a href="#unavailable">See statuses and timestamps</a>.
          </p>
        )}
      </div>
      <div className={styles.subBlock}>
        <div className={styles.subHead}>
          <h3>Quiet hours in the first 24 hours</h3>
          <span>Share of observed hourly buckets with zero volume</span>
        </div>
        {inactivity.metric.status === "COMPUTED" ? (
          <>
            <ShareBar
              title="First-day activity"
              unit="Share of observed hours with zero volume"
              share={observed > 0 ? zero / observed : 0}
              shareDisplay={inactivity.metric.display}
              leftLabel={`${zero} quiet hours`}
              rightLabel={`${Math.max(observed - zero, 0)} active hours`}
              framed={false}
            />
            {!findingKeys.has("inactivity") ? <Reading>{inactivityInterpretation(metrics)}</Reading> : null}
          </>
        ) : (
          <p className={styles.sectionEmpty}>
            Opening-hour inactivity is not measured. <a href="#unavailable">See statuses and timestamps</a>.
          </p>
        )}
      </div>
    </section>
  );
}

function FlowSection({ flow, findingKeys }: { flow: FlowBlock; findingKeys: Set<string> }) {
  const order = ["h24", "h6", "h1", "m30", "m15", "m5"];
  const windows = order
    .filter((key) => flow.windows[key])
    .map((key) => {
      const row = flow.windows[key]!;
      return {
        key,
        label: FLOW_LABEL[key] ?? key,
        buyShare: row.buy_share,
        buys: row.buys,
        sells: row.sells,
        volumeUsd: row.volume_usd,
        uniqueTraders: row.unique_traders,
        observedAt: row.observed_at,
      };
    });
  const h24 = flow.windows.h24;

  return (
    <section className={`${styles.section} ${styles.sectionRule}`} aria-labelledby="flow">
      <SectionHead
        id="flow"
        title="Trading flow"
        lead="Rolling buy/sell windows for the launch pool at the latest flow observation. These are current observations, not launch history, and collection is forward-only."
      />
      {!flow.available || windows.length === 0 ? (
        <Reading>{flowInterpretation(flow)}</Reading>
      ) : (
        <>
          <FlowWindowPicker windows={windows} />
          {!findingKeys.has("flow") ? <Reading>{flowInterpretation(flow)}</Reading> : null}
          {h24 ? (
            <p className={styles.sectionNote}>
              Headline window: 24 hours. Latest observation{" "}
              <span className="mono">{formatUtc(flow.observed_at)}</span>. Flow totals cover the
              launch pool only; cross-pool totals are in the next section.
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}

function CrossPoolSection({ block, findingKeys }: { block: CrossPoolBlock; findingKeys: Set<string> }) {
  const head = pickCrossHead(block);
  const history = head?.history ?? [];
  const historyPoints = head ? crossHistoryPoints(head) : [];
  const poolBars = head ? crossPoolBars(head) : [];
  const poolCounts = history.map((point) => point.pools_observed);
  const minPools = poolCounts.length > 0 ? Math.min(...poolCounts) : null;
  const maxPools = poolCounts.length > 0 ? Math.max(...poolCounts) : null;
  const win = head ? crossWindowLabel(head.window) : "";
  const periodMinutes = head ? Math.round(head.period_seconds / 60) : 0;

  return (
    <section className={`${styles.section} ${styles.sectionRule}`} aria-labelledby="cross-pool">
      <SectionHead
        id="cross-pool"
        title="Cross-pool activity"
        lead="Every known pool of this mint, summed one rolling window at a time at each observation. The launch pool is kept separate and never added twice. Collection is forward-only."
      />
      {!block.available || !head ? (
        <Reading>{crossPoolInterpretation(block)}</Reading>
      ) : (
        <div className={styles.chartStack}>
          <SeriesChart
            title={`Cross-pool rolling ${win} volume at each observation`}
            unit={`USD · rolling ${win} total`}
            xLabel={`Observation time (UTC) · stored per ${periodMinutes}-minute period`}
            points={historyPoints}
            emptyText="Fewer than two stored observations have a volume for this window, so no trend line is drawn. The latest totals remain available in the overview and technical details."
            format="usd"
          />
          {!findingKeys.has("cross_pool") ? <Reading>{crossPoolInterpretation(block)}</Reading> : null}
          <BarChart
            title={`Rolling ${win} volume by pool at the latest observation`}
            unit={`USD · rolling ${win} total`}
            points={poolBars}
            emptyText="No pool reported a positive volume for this window, so no distribution is drawn."
            format="usd"
          />
          <p className={styles.chartNote}>
            Each point is the rolling {win} volume reported across the observed pools at the
            observation time shown. That rolling total is not the volume of the {periodMinutes}
            -minute observation period. The latest observation ({formatUtc(head.observed_at)})
            belongs to the fixed {periodMinutes}-minute period starting {formatUtc(head.period_start)}.
            {minPools !== null && maxPools !== null && minPools !== maxPools
              ? ` Stored observations cover different pool counts (${minPools} to ${maxPools} pools), so a change between points mixes coverage and activity.`
              : ""}
            {head.complete
              ? ` All ${head.pools_total} known pools contributed at the latest observation.`
              : ` At the latest observation, ${head.pools_observed} of ${head.pools_total} known pools contributed; coverage is incomplete, so the total is not token-wide.`}
          </p>
        </div>
      )}
    </section>
  );
}

function CohortSection({
  outcomes,
  benchmarks,
  findingKeys,
}: {
  outcomes: OutcomesBlock;
  benchmarks: Benchmarks;
  findingKeys: Set<string>;
}) {
  const computedOutcomes = outcomes.benchmarks.filter((entry) => entry.status === "COMPUTED");
  const selfUnmeasured = outcomes.benchmarks.filter((entry) => entry.subject_status !== "COMPUTED");
  const peerShortfall = outcomes.benchmarks.filter(
    (entry) => entry.subject_status === "COMPUTED" && entry.status !== "COMPUTED",
  );
  const computedSlots = benchmarks.horizons.filter((slot) => slot.snapshot?.status === "COMPUTED");
  const unavailableSlots = benchmarks.horizons.filter((slot) => slot.snapshot?.status !== "COMPUTED");
  const peerMinimum = benchmarks.rules.peer_minimum ?? String(outcomes.benchmarks[0]?.peers_required ?? "20");
  const snapshotReasons = Array.from(
    new Set(
      unavailableSlots.map(
        (slot) =>
          slot.reason ??
          (slot.snapshot ? "No percentile is published for this horizon." : "No benchmark exists for this horizon."),
      ),
    ),
  );

  return (
    <section className={`${styles.section} ${styles.sectionRule}`} aria-labelledby="cohort">
      <SectionHead
        id="cohort"
        title="Historical cohort comparison"
        lead={`This token against comparable launches at the same age. A percentile is published only when at least ${peerMinimum} comparable launches have a measured value. Below that minimum Rigzy shows measured values and peer counts, but no rank.`}
      />

      {computedOutcomes.length > 0 ? (
        <div className={styles.chartStack}>
          {computedOutcomes.map((entry) => (
            <div key={entry.key}>
              <BulletScale
                title={`${entry.label} — this token vs comparable launches`}
                unit={entry.unit === "seconds" ? "Time after launch" : "Percent"}
                value={entry.value}
                valueDisplay={outcomeValueDisplay(entry.unit, entry.value)}
                p25={entry.p25}
                p50={entry.p50}
                p75={entry.p75}
                p90={entry.p90}
                min={entry.min_value}
                max={entry.max_value}
                format={entry.unit === "seconds" ? "seconds" : "percent"}
              />
              {!findingKeys.has(`outcome:${entry.key}`) ? <Reading>{outcomeInterpretation(entry)}</Reading> : null}
            </div>
          ))}
        </div>
      ) : null}

      {selfUnmeasured.length > 0 ? (
        <div className={styles.subBlock}>
          <div className={styles.subHead}>
            <h3>Not ranked: no measured value for this token</h3>
          </div>
          <p className={styles.sectionNote}>
            Rigzy ranks only metrics this token has measured. The missing source series is explained
            in the overview, so nothing is invented for these rows.
          </p>
          <ul className={styles.statusList} aria-label="Unmeasured outcomes">
            {selfUnmeasured.map((entry) => (
              <li key={entry.key}>
                <span>{entry.label}</span>
                <StatusBadge status={entry.subject_status} />
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {peerShortfall.length > 0 ? (
        <div className={styles.subBlock}>
          <div className={styles.subHead}>
            <h3>Measured, but waiting for a {peerMinimum}-peer sample</h3>
          </div>
          <p className={styles.sectionNote}>
            A percentile needs at least {peerMinimum} comparable launches with a measured value. At
            the matched level, the measured peer count is still below that minimum.
          </p>
          <ul className={styles.peerList}>
            {peerShortfall.map((entry) => {
              const required = entry.peers_required;
              const measured = entry.n_computed;
              const fill = required > 0 ? Math.min(100, (measured / required) * 100) : 0;
              return (
                <li key={entry.key} className={styles.peerRow}>
                  <div className={styles.peerRowHead}>
                    <span>{entry.label}</span>
                    <span className={styles.peerValue}>{outcomeValueDisplay(entry.unit, entry.value)}</span>
                  </div>
                  <div className={styles.peerMeter} aria-hidden="true">
                    <span style={{ width: `${fill}%` }} />
                  </div>
                  <p className={styles.peerMeta}>
                    {measured} of {required} measured peers needed · {entry.n_peers} launches in the
                    matched group · level {entry.level ?? "—"}
                  </p>
                  <p className={styles.peerMeta}>{entry.coverage_note}.</p>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      {computedSlots.length > 0 ? (
        <div className={styles.subBlock}>
          <div className={styles.subHead}>
            <h3>Hourly snapshot cohort</h3>
          </div>
          <CohortPanel slots={computedSlots} />
        </div>
      ) : null}

      {unavailableSlots.length > 0 ? (
        <div className={styles.subBlock}>
          <div className={styles.subHead}>
            <h3>
              Hourly snapshot cohort: no comparison at{" "}
              {listLabels(unavailableSlots.map((slot) => (HORIZON_LABEL[slot.horizon] ?? slot.horizon).toLowerCase()))}
            </h3>
          </div>
          <p className={styles.sectionNote}>{snapshotReasons.join(" ")}</p>
        </div>
      ) : null}

      <p className={styles.sectionNote}>
        Matching method, peer counts and benchmark tables are in{" "}
        <a href="#technical">Technical details</a>.
      </p>
    </section>
  );
}

function FreshnessBlock({ detail, metrics }: { detail: TokenDetail; metrics: TokenMetrics }) {
  const run = detail.freshness.last_observe;
  const runOk = run?.outcome === "ok";
  const tokenAt = detail.freshness.last_observed_at ?? detail.token.last_observed_at;
  const flowAt = detail.flow?.observed_at ?? detail.flow?.last_observed_at ?? null;
  const crossAt = detail.cross_pool?.observed_at ?? null;
  const observationTimes = [tokenAt, flowAt, crossAt]
    .filter((value): value is string => Boolean(value))
    .map((value) => new Date(value).getTime())
    .filter(Number.isFinite);
  const latestObservation = observationTimes.length > 0 ? Math.max(...observationTimes) : null;
  const runFinished = run?.finished_at ? new Date(run.finished_at).getTime() : null;
  const runAfterObservations =
    runOk && runFinished !== null && latestObservation !== null && runFinished > latestObservation;

  const runValue = run ? (run.outcome === "ok" ? formatUtc(run.finished_at) : "Not recorded") : "Not recorded";
  const runNote = run
    ? run.outcome === "ok"
      ? `${run.age_seconds !== null ? `Finished ${formatAge(run.age_seconds)} before the API answered. ` : ""}A successful run does not mean every dataset above was refreshed.`
      : `The latest run finished with outcome ${run.outcome}${run.finished_at ? ` at ${formatUtc(run.finished_at)}` : ""}.`
    : "No ingestion run is recorded yet.";

  const rows: Array<{ label: string; value: string; note: string; mutedValue?: boolean }> = [
    {
      label: "Last token observation",
      value: tokenAt ? formatUtc(tokenAt) : "—",
      note: `${tokenAt ? "Launch record and stored token metrics" : "No token observation stored"} · ${formatCount(detail.token.observation_count)} stored observations`,
    },
    {
      label: "Last flow observation",
      value: flowAt ? formatUtc(flowAt) : "—",
      note: detail.flow?.available ? "Rolling buy/sell windows for the launch pool" : "No flow observation stored",
    },
    {
      label: "Last cross-pool observation",
      value: crossAt ? formatUtc(crossAt) : "—",
      note: detail.cross_pool?.available ? "Rolling windows across observed pools" : "No cross-pool observation stored",
    },
    {
      label: "Last successful ingestion run",
      value: runValue,
      note: runNote,
      mutedValue: !runOk,
    },
    {
      label: "Latest metric computation",
      value: metrics.computed_at ? formatUtc(metrics.computed_at) : "—",
      note: "When the API last computed these metric values",
    },
  ];

  return (
    <div>
      <p className={styles.techLead}>
        Each dataset keeps its own observation time. All times are UTC. A successful ingestion run
        does not mean every dataset was refreshed.
      </p>
      <dl className={styles.freshnessGrid}>
        {rows.map((row) => (
          <div key={row.label} className={styles.freshnessRow}>
            <dt className={styles.freshnessLabel}>{row.label}</dt>
            <dd className={styles.freshnessValue}>
              <span className={`mono ${row.mutedValue ? styles.freshnessMuted : ""}`}>{row.value}</span>
              <span className={styles.freshnessNote}>{row.note}</span>
            </dd>
          </div>
        ))}
      </dl>
      {runAfterObservations ? (
        <p className={styles.freshnessNotice}>
          The latest ingestion run succeeded at {formatUtc(run?.finished_at ?? null)}, after at
          least one dataset was last observed. A successful ingestion run does not mean every
          dataset was refreshed; the timestamps above are the last observation of each dataset.
        </p>
      ) : null}
      {run && !runOk ? (
        <p className={styles.freshnessAlert}>
          The latest ingestion run did not succeed (outcome {run.outcome}
          {run.finished_at ? ` at ${formatUtc(run.finished_at)}` : ""}). The observations above come
          from earlier collection.
        </p>
      ) : null}
      {!run ? (
        <p className={styles.freshnessAlert}>
          No ingestion run is recorded yet. The observations above are the only stored readings.
        </p>
      ) : null}
    </div>
  );
}

function coverageRows(metrics: TokenMetrics): MetricRow[] {
  const rows: MetricRow[] = HORIZON_KEYS.map((horizon) => ({
    label: `price ${horizon}`,
    metric: metrics.price_change.horizons[horizon]!,
  }));
  rows.push({ label: "volume decay", metric: metrics.volume_decay.metric });
  rows.push({ label: "inactivity 24h", metric: metrics.inactivity_24h.metric });
  rows.push({ label: "intraday range", metric: metrics.intraday_range.metric });
  rows.push({ label: "volatility (hourly)", metric: metrics.volatility.metric });
  rows.push({ label: "max drawdown", metric: metrics.max_drawdown.metric });
  rows.push({ label: "time to peak", metric: metrics.time_to_peak.metric });
  return rows;
}

function TechnicalDetails({
  detail,
  metrics,
  outcomes,
  benchmarks,
}: {
  detail: TokenDetail;
  metrics: TokenMetrics;
  outcomes: OutcomesBlock;
  benchmarks: Benchmarks;
}) {
  const { token, canonical_pool: pool } = detail;
  const c = metrics.volume_decay.components;
  const horizons = metrics.price_change.horizons;
  const flow = detail.flow;
  const flowOrder = ["h24", "h6", "h1", "m30", "m15", "m5"];
  const flowRows = flow
    ? flowOrder.filter((key) => flow.windows[key]).map((key) => ({ key, label: FLOW_LABEL[key] ?? key, row: flow.windows[key]! }))
    : [];
  const flowH24 = flow?.windows.h24;
  const cross = detail.cross_pool;
  const head = cross ? pickCrossHead(cross) : null;
  const win = head ? crossWindowLabel(head.window) : "";
  const periodMinutes = head ? Math.round(head.period_seconds / 60) : 0;

  return (
    <section className={`${styles.section} ${styles.sectionRule}`} aria-labelledby="technical">
      <SectionHead
        id="technical"
        title="Technical details"
        lead="Stored values, coverage, methodology, timestamps and provenance. Open a panel to inspect the record."
      />
      <div className={styles.techList}>
        <RawDetails title="Freshness and observation times">
          <FreshnessBlock detail={detail} metrics={metrics} />
        </RawDetails>

        <RawDetails title="Metric coverage and timestamps">
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Metric</th>
                  <th scope="col">Status</th>
                  <th scope="col">Scope</th>
                  <th scope="col">Bucket</th>
                  <th scope="col">Retrieved</th>
                  <th scope="col">Computed</th>
                </tr>
              </thead>
              <tbody>
                {coverageRows(metrics).map((row) => (
                  <tr key={row.label}>
                    <td>{row.label}</td>
                    <td>
                      <StatusBadge status={row.metric.status} />
                    </td>
                    <td className="mono">{row.metric.series_scope ?? "—"}</td>
                    <td className="mono">{formatUtc(row.metric.bucket_at)}</td>
                    <td className="mono">{formatUtc(row.metric.retrieved_at)}</td>
                    <td className="mono">{formatUtc(row.metric.computed_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </RawDetails>

        <RawDetails title="Raw price and path values">
          <div className={styles.metricGrid}>
            <MetricTile bare label="1 hour" metric={horizons["1h"]!} />
            <MetricTile bare label="6 hours" metric={horizons["6h"]!} />
            <MetricTile bare label="24 hours" metric={horizons["24h"]!} />
            <MetricTile bare label="7 days" metric={horizons["7d"]!} />
            <MetricTile bare label="Intraday range" metric={metrics.intraday_range.metric} tone="neutral" />
            <MetricTile bare label="Volatility, hourly" metric={metrics.volatility.metric} tone="neutral" />
            <MetricTile bare label="Max drawdown" metric={metrics.max_drawdown.metric} />
            <MetricTile bare label="Time to peak" metric={metrics.time_to_peak.metric} tone="neutral" />
          </div>
          {metrics.price_change.entry ? (
            <p className={styles.entryNote}>
              Entry open <span className="mono">{metrics.price_change.entry.value.toPrecision(6)}</span> in bucket{" "}
              <span className="mono">{formatUtc(metrics.price_change.entry.bucket_at)}</span>.
            </p>
          ) : (
            <p className={styles.entryNote}>No entry price was recorded, so no ratio can be formed.</p>
          )}
          <div className={styles.components}>
            <div>
              <span className={styles.componentLabel}>First 24 hours</span>
              <ul>
                <li><span>entry open</span><span className="mono">{metrics.intraday_range.entry !== null ? metrics.intraday_range.entry.toPrecision(6) : "—"}</span></li>
                <li><span>high</span><span className="mono">{metrics.intraday_range.high !== null ? metrics.intraday_range.high.toPrecision(6) : "—"}</span></li>
                <li><span>low</span><span className="mono">{metrics.intraday_range.low !== null ? metrics.intraday_range.low.toPrecision(6) : "—"}</span></li>
                <li><span>buckets observed / expected</span><span className="mono">{metrics.intraday_range.observed_buckets ?? "—"} / {metrics.intraday_range.expected_buckets ?? "—"}</span></li>
                <li><span>hourly log returns</span><span className="mono">{metrics.volatility.returns ?? "—"}</span></li>
              </ul>
            </div>
            <div>
              <span className={styles.componentLabel}>Peak and trough</span>
              <ul>
                <li><span>peak close</span><span className="mono">{metrics.max_drawdown.peak !== null ? metrics.max_drawdown.peak.toPrecision(6) : "—"}</span></li>
                <li><span>peak at</span><span className="mono">{formatUtc(metrics.max_drawdown.peak_at)}</span></li>
                <li><span>trough close</span><span className="mono">{metrics.max_drawdown.trough !== null ? metrics.max_drawdown.trough.toPrecision(6) : "—"}</span></li>
                <li><span>trough at</span><span className="mono">{formatUtc(metrics.max_drawdown.trough_at)}</span></li>
                <li><span>buckets observed / expected</span><span className="mono">{metrics.max_drawdown.observed_buckets ?? "—"} / {metrics.max_drawdown.expected_buckets ?? "—"}</span></li>
              </ul>
            </div>
          </div>
        </RawDetails>

        <RawDetails title="Raw volume and inactivity values">
          <div className={styles.components}>
            <div>
              <span className={styles.componentLabel}>Volume (USD)</span>
              <ul>
                <li><span>day 0, partial</span><span className="mono">{c.v0_partial?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>day 1</span><span className="mono">{c.v1?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>day 7</span><span className="mono">{c.v7?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>day 30</span><span className="mono">{c.v30?.toLocaleString("en-US") ?? "—"}</span></li>
                <li><span>decay ratio</span><span className="mono">{metrics.volume_decay.metric.display ?? metrics.volume_decay.metric.status_text}</span></li>
              </ul>
            </div>
            <div>
              <span className={styles.componentLabel}>Inactivity window</span>
              <ul>
                <li><span>buckets observed</span><span className="mono">{metrics.inactivity_24h.observed_buckets ?? "—"}</span></li>
                <li><span>buckets expected</span><span className="mono">{metrics.inactivity_24h.expected_buckets ?? "—"}</span></li>
                <li><span>zero-volume buckets</span><span className="mono">{metrics.inactivity_24h.zero_buckets ?? "—"}</span></li>
              </ul>
              {metrics.inactivity_24h.metric.note ? <p className={styles.entryNote}>{metrics.inactivity_24h.metric.note}</p> : null}
            </div>
          </div>
        </RawDetails>

        <RawDetails title="Raw trading flow values and coverage">
          {flow ? (
            <div className={styles.components}>
              <div>
                <span className={styles.componentLabel}>Rolling windows</span>
                <ul>
                  {flowRows.map(({ key, label, row }) => (
                    <li key={key}>
                      <span>{label}</span>
                      <span className="mono">
                        {row.buys ?? "—"} buys / {row.sells ?? "—"} sells / {usd(row.volume_usd)} /{" "}
                        {row.unique_traders ?? "—"} traders
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <span className={styles.componentLabel}>Coverage</span>
                <ul>
                  <li><span>observations</span><span className="mono">{flow.observations}</span></li>
                  <li><span>first observed</span><span className="mono">{formatUtc(flow.first_observed_at)}</span></li>
                  <li><span>latest observed</span><span className="mono">{formatUtc(flow.observed_at)}</span></li>
                  <li><span>FDV (24h read)</span><span className="mono">{usd(flowH24?.fdv_usd ?? null)}</span></li>
                  <li><span>market cap (24h read)</span><span className="mono">{usd(flowH24?.market_cap_usd ?? null)}</span></li>
                  <li><span>base price (24h read)</span><span className="mono">{flowH24?.base_price_usd != null ? flowH24.base_price_usd.toPrecision(6) : "—"}</span></li>
                  {flow.reserve ? (
                    <>
                      <li><span>reserve first</span><span className="mono">{usd(flow.reserve.first_reserve_usd)} at {formatUtc(flow.reserve.first_observed_at)}</span></li>
                      <li><span>reserve latest</span><span className="mono">{usd(flow.reserve.last_reserve_usd)} at {formatUtc(flow.reserve.last_observed_at)}</span></li>
                      <li><span>reserve change</span><span className="mono">{flow.reserve.change_ratio === null ? "not measurable yet" : `${(flow.reserve.change_ratio * 100).toFixed(1)}%`}</span></li>
                    </>
                  ) : null}
                </ul>
                {flow.reserve ? <p className={styles.entryNote}>{flow.reserve.coverage_note}</p> : null}
              </div>
            </div>
          ) : (
            <p className={styles.entryNote}>No flow block was returned for this token.</p>
          )}
        </RawDetails>

        <RawDetails title="Raw cross-pool values and observation history">
          {cross && head ? (
            <div className={styles.components}>
              <div>
                <span className={styles.componentLabel}>Latest observation, rolling {win} total</span>
                <ul>
                  <li><span>observed at</span><span className="mono">{formatUtc(head.observed_at)}</span></li>
                  <li><span>fixed observation period</span><span className="mono">{periodMinutes} minutes from {formatUtc(head.period_start)}</span></li>
                  <li><span>volume</span><span className="mono">{usd(head.volume_usd)}</span></li>
                  <li><span>buys / sells</span><span className="mono">{head.buys ?? "—"} / {head.sells ?? "—"}</span></li>
                  <li><span>pools contributing</span><span className="mono">{head.pools_observed} / {head.pools_total} known pools</span></li>
                  <li><span>known pools ever observed</span><span className="mono">{cross.pools_with_observations} / {cross.pools_total}</span></li>
                  <li><span>pools missing volume</span><span className="mono">{head.pools_missing_volume}</span></li>
                  <li><span>largest pool share</span><span className="mono">{shareText(head.largest_pool_share)}</span></li>
                  <li><span>launch pool volume</span><span className="mono">{usd(head.canonical?.volume_usd ?? null)}</span></li>
                  <li><span>launch pool share of total</span><span className="mono">{shareText(head.canonical?.share_of_total ?? null)}</span></li>
                </ul>
                <p className={styles.entryNote}>{head.coverage_note}.</p>
              </div>
              <div>
                <span className={styles.componentLabel}>Observation history, rolling {win}</span>
                <ul>
                  {head.history.length > 0 ? (
                    head.history.map((point, index) => (
                      <li key={`${point.observed_at}-${index}`}>
                        <span className="mono">{formatUtc(point.observed_at)} · period {formatUtc(point.period_start)}</span>
                        <span className="mono">{usd(point.volume_usd)} · {point.pools_observed} pools · {point.buys ?? "—"} buys / {point.sells ?? "—"} sells</span>
                      </li>
                    ))
                  ) : (
                    <li><span>No stored observation for this window.</span></li>
                  )}
                </ul>
                <span className={`${styles.componentLabel} ${styles.labelGap}`}>Pool contributions, latest observation</span>
                <ul>
                  {head.pools.length > 0 ? (
                    head.pools.map((poolRow) => (
                      <li key={poolRow.address}>
                        <span className="mono">{shortAddress(poolRow.address, 4, 4)}{poolRow.is_canonical ? " (launch)" : ""} · {poolRow.dex ?? "unknown"}</span>
                        <span className="mono">{usd(poolRow.volume_usd)} / {shareText(poolRow.volume_share)}</span>
                      </li>
                    ))
                  ) : (
                    <li><span>No positive-volume pools in this window.</span></li>
                  )}
                  {head.pools_truncated ? <li><span>more pools</span><span className="mono">not listed</span></li> : null}
                </ul>
              </div>
            </div>
          ) : (
            <p className={styles.entryNote}>No cross-pool block was returned for this token.</p>
          )}
        </RawDetails>

        <RawDetails title="Outcome benchmarks, peer counts and matching level">
          {outcomes.benchmarks.length > 0 ? (
            <div className={styles.tableWrap}>
              <table className={`${styles.table} ${styles.compactTable}`}>
                <thead>
                  <tr>
                    <th scope="col">Outcome</th>
                    <th scope="col">This token</th>
                    <th scope="col">Own status</th>
                    <th scope="col">Benchmark status</th>
                    <th scope="col">Peers measured / needed</th>
                    <th scope="col">Launches in group</th>
                    <th scope="col">Level and window</th>
                    <th scope="col">Coverage note</th>
                  </tr>
                </thead>
                <tbody>
                  {outcomes.benchmarks.map((entry) => (
                    <tr key={entry.key}>
                      <td>{entry.label}</td>
                      <td className="mono">{outcomeValueDisplay(entry.unit, entry.value)}</td>
                      <td><StatusBadge status={entry.subject_status} /></td>
                      <td><StatusBadge status={entry.status} /></td>
                      <td className="mono">{entry.n_computed} / {entry.peers_required}</td>
                      <td className="mono">{entry.n_peers}</td>
                      <td className="mono">
                        {entry.level ?? "—"}
                        {entry.window_start && entry.window_end ? ` · ${entry.window_start} to ${entry.window_end}` : ""}
                      </td>
                      <td>{entry.coverage_note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className={styles.entryNote}>No outcome benchmark rows were returned.</p>
          )}
          {outcomes.note ? <p className={styles.entryNote}>{outcomes.note}.</p> : null}
        </RawDetails>

        <RawDetails title="Hourly snapshot cohort, peer counts and matching method">
          {benchmarks.horizons.length > 0 ? (
            <div className={styles.tableWrap}>
              <table className={`${styles.table} ${styles.compactTable}`}>
                <thead>
                  <tr>
                    <th scope="col">Horizon</th>
                    <th scope="col">Metric status</th>
                    <th scope="col">Snapshot status</th>
                    <th scope="col">Percentile</th>
                    <th scope="col">Peers measured / needed</th>
                    <th scope="col">Launches in group</th>
                    <th scope="col">Matching level</th>
                    <th scope="col">Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {benchmarks.horizons.map((slot) => (
                    <tr key={slot.horizon}>
                      <td>{HORIZON_LABEL[slot.horizon] ?? slot.horizon}</td>
                      <td><StatusBadge status={slot.metric_status} /></td>
                      <td>
                        {slot.snapshot ? (
                          <StatusBadge status={slot.snapshot.status} />
                        ) : (
                          <StatusBadge status="UNAVAILABLE" label="no snapshot" />
                        )}
                      </td>
                      <td className="mono">{slot.snapshot?.percentile_display ?? "—"}</td>
                      <td className="mono">
                        {slot.snapshot ? `${slot.snapshot.n_computed} / ${slot.snapshot.peers_required}` : "—"}
                      </td>
                      <td className="mono">{slot.snapshot ? slot.snapshot.n_peers : "—"}</td>
                      <td>
                        {slot.snapshot
                          ? `${slot.snapshot.level} — ${describeLevel(slot.snapshot.level, slot.snapshot.window_start, slot.snapshot.window_end)}`
                          : "—"}
                      </td>
                      <td>{slot.reason ?? (slot.snapshot ? slot.snapshot.status.replaceAll("_", " ").toLowerCase() : "No benchmark exists for this horizon.")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className={styles.entryNote}>No cohort snapshot rows were returned.</p>
          )}
          <span className={`${styles.componentLabel} ${styles.labelGap}`}>Matching method and rules</span>
          <ul className={styles.ruleList}>
            <li><span>Snapshot time</span><span className="mono">{benchmarks.snapshot_at ? formatUtc(benchmarks.snapshot_at) : "No snapshot stored"}</span></li>
            <li><span>Minimum peers</span><span className="mono">{benchmarks.rules.peer_minimum} measured comparable launches</span></li>
            {benchmarks.rules.seven_day_minimum ? (
              <li><span>Seven-day minimum</span><span className="mono">{benchmarks.rules.seven_day_minimum} measured comparable launches</span></li>
            ) : null}
            <li><span>Matching levels</span><span>{benchmarks.rules.levels}</span></li>
            <li><span>Percentile</span><span>{benchmarks.rules.percentile}</span></li>
            <li><span>Liquidity</span><span>{benchmarks.rules.liquidity}</span></li>
          </ul>
        </RawDetails>

        <RawDetails title="History qualification and token flags">
          <span className={styles.componentLabel}>History qualification</span>
          {detail.history.complete ? (
            <p className={styles.entryNote}>History is marked complete for the stored source series.</p>
          ) : (
            <>
              <ul className={styles.reasonList}>
                {detail.history.reasons.map((reason) => (
                  <li key={reason.code}>
                    <span className="mono">{reason.code}</span> — {reason.detail}
                  </li>
                ))}
              </ul>
              <p className={styles.entryNote}>
                Values remain measured where available, but a missing candle is reported as a gap,
                not as a flat or zero move.
              </p>
            </>
          )}
          <span className={`${styles.componentLabel} ${styles.labelGap}`}>Token flags</span>
          {token.flags.length > 0 ? (
            <ul className={styles.flagList}>
              {token.flags.map((flag) => (
                <li key={flag.flag}>
                  <span className="mono">{flag.flag}</span>
                  {flag.detail ? ` — ${flag.detail}` : null}
                  {flag.last_seen_at ? ` · last seen ${formatUtc(flag.last_seen_at)}` : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className={styles.entryNote}>No token flags are stored.</p>
          )}
        </RawDetails>

        <RawDetails title="Canonical launch pool">
          {pool ? (
            <>
              <p className={`mono ${styles.poolAddress}`}>{pool.address}</p>
              <dl className={styles.poolFacts}>
                <div><dt>Created</dt><dd className="mono">{formatUtc(pool.created_at)}</dd></div>
                <div><dt>DEX</dt><dd>{pool.dex}</dd></div>
                <div><dt>Reserve now</dt><dd className="mono">{pool.reserve_usd_current === null ? "—" : `$${pool.reserve_usd_current.toLocaleString("en-US", { maximumFractionDigits: 0 })}`}</dd></div>
                <div><dt>Reserve note</dt><dd>{pool.reserve_note}</dd></div>
                <div><dt>Read at</dt><dd className="mono">{formatUtc(pool.reserve_usd_at)}</dd></div>
              </dl>
            </>
          ) : (
            <p className={styles.entryNote}>No canonical pool was resolved for this mint, so no candle series could be measured.</p>
          )}
        </RawDetails>
      </div>
    </section>
  );
}

export default async function TokenPage({ params }: PageProps) {
  const { mint } = await params;

  if (!isValidMint(mint)) {
    return <NotObserved mint={mint} invalid />;
  }

  let detail: TokenDetail;
  let metrics: TokenMetrics;
  let benchmarks: Benchmarks;
  try {
    // Read the token page outside the fetch cache so a cached 404 can never hide a
    // token that was just resolved on demand.
    detail = await getToken(mint, true);
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 404) {
      return <ReadFailure mint={mint} />;
    }
    try {
      const resolved = await resolveToken(mint);
      if (!resolved.observed) {
        if (resolved.status === "budget_exhausted" || resolved.status === "rate_limited") {
          return (
            <ResolveFailure
              mint={mint}
              message="The provider budget or rate limit stopped this lookup. No data was invented. Try again later."
            />
          );
        }
        if (resolved.status === "api_failure" || resolved.status === "auth_failure" || resolved.status === "auth_failed") {
          return (
            <ResolveFailure
              mint={mint}
              message={resolved.message || "The data provider did not answer. No data was invented."}
            />
          );
        }
        return <NotObserved mint={mint} />;
      }
      detail = await getToken(mint, true);
    } catch (resolveError) {
      if (resolveError instanceof ApiError && resolveError.status === 422) {
        return <NotObserved mint={mint} invalid />;
      }
      return (
        <ResolveFailure
          mint={mint}
          message={
            resolveError instanceof ApiError
              ? resolveError.message
              : "The resolve request failed. No data was invented."
          }
        />
      );
    }
  }
  try {
    [metrics, benchmarks] = await Promise.all([
      getTokenMetrics(mint, true),
      getTokenBenchmarks(mint, true),
    ]);
  } catch {
    return <ReadFailure mint={mint} />;
  }

  const { token } = detail;
  const horizons = metrics.price_change.horizons;
  const outcomes: OutcomesBlock = detail.outcomes ?? { available: false, benchmarks: [], note: "" };

  const pricePoints: ChartPoint[] = HORIZON_KEYS.flatMap((key): ChartPoint[] => {
    const metric = horizons[key];
    if (!metric || metric.status !== "COMPUTED") return [];
    return [
      {
        at: metric.bucket_at ?? token.launch_at,
        label: HORIZON_LABEL[key] ?? key,
        value: metric.value,
        display: metric.display,
      },
    ];
  });

  const c = metrics.volume_decay.components;
  const volumePoints: ChartPoint[] = (
    [
      { key: "v1", label: "Day 1", dateAfterDays: 1 },
      { key: "v7", label: "Day 7", dateAfterDays: 7 },
      { key: "v30", label: "Day 30", dateAfterDays: 30 },
    ] as const
  ).flatMap((row): ChartPoint[] => {
    const value = c[row.key];
    if (value === null || value === undefined) return [];
    const at = new Date(token.launch_ts * 1000 + row.dateAfterDays * 86400 * 1000).toISOString();
    return [{ at, label: row.label, value, display: usdFull(value) }];
  });

  const findingList = keyFindings(metrics, detail.flow, detail.cross_pool, outcomes, benchmarks.horizons);
  const findingKeys = new Set<string>();
  for (const finding of findingList) {
    findingKeys.add(finding.key);
    if (finding.sourceKey) findingKeys.add(finding.sourceKey);
  }

  const crossHead = detail.cross_pool ? pickCrossHead(detail.cross_pool) : null;
  const poolBars = crossHead ? crossPoolBars(crossHead) : [];
  const visualData: VisualData = {
    metrics,
    flow: detail.flow,
    outcomes,
    benchmarks,
    pricePoints,
    volumePoints,
    poolBars,
  };

  return (
    <main className={`shell ${styles.page}`}>
      <Link className={styles.back} href="/" title="Back to the Rigzy search">
        ← Rigzy
      </Link>

      <Identity detail={detail} />

      <Overview
        findings={findingList}
        data={visualData}
        detail={detail}
        metrics={metrics}
        crossHead={crossHead}
      />

      <PricePerformanceSection metrics={metrics} pricePoints={pricePoints} findingKeys={findingKeys} />
      <VolumeSection
        metrics={metrics}
        launchTs={token.launch_ts}
        volumePoints={volumePoints}
        findingKeys={findingKeys}
      />
      {detail.flow ? <FlowSection flow={detail.flow} findingKeys={findingKeys} /> : null}
      {detail.cross_pool ? <CrossPoolSection block={detail.cross_pool} findingKeys={findingKeys} /> : null}
      <CohortSection outcomes={outcomes} benchmarks={benchmarks} findingKeys={findingKeys} />

      <TechnicalDetails detail={detail} metrics={metrics} outcomes={outcomes} benchmarks={benchmarks} />

      <DataAttribution className={styles.reportAttribution} />
    </main>
  );
}
