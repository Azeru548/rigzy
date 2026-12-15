import type {
  BenchmarkSlot,
  CrossPoolBlock,
  FlowBlock,
  OutcomeBenchmark,
  TokenMetrics,
} from "./api";
import { formatAge, formatUtc } from "./format";

/**
 * Plain-English readings derived only from values and statuses the API returned.
 * Every function returns an honest sentence for a missing value too: it names the
 * status reason and never turns a gap into a conclusion.
 */

function pct(value: number): string {
  return `${value >= 0 ? "+" : ""}${(value * 100).toFixed(1)}%`;
}

function usd(value: number | null | undefined): string {
  if (value === null || value === undefined) return "no recorded value";
  if (Math.abs(value) >= 1_000_000) return `$${(value / 1_000_000).toFixed(2)}M`;
  if (Math.abs(value) >= 1_000) return `$${(value / 1_000).toFixed(1)}K`;
  return `$${value.toFixed(2)}`;
}

const HORIZON_LABELS: Record<string, string> = {
  "1h": "1 hour",
  "6h": "6 hours",
  "24h": "24 hours",
  "7d": "7 days",
};

const CROSS_WINDOW_LABELS: Record<string, string> = {
  h24: "24-hour",
  h6: "6-hour",
  h1: "1-hour",
  m30: "30-minute",
  m15: "15-minute",
  m5: "5-minute",
};

export function crossWindowLabel(window: string): string {
  return CROSS_WINDOW_LABELS[window] ?? window;
}

/** Computed price horizons only. Missing horizons are summarised once by the page. */
export function priceInterpretation(metrics: TokenMetrics): string[] {
  const lines: string[] = [];
  for (const key of ["1h", "6h", "24h", "7d"]) {
    const metric = metrics.price_change.horizons[key];
    const label = HORIZON_LABELS[key] ?? key;
    if (!metric || metric.status !== "COMPUTED" || metric.value === null) continue;
    const v = metric.value;
    const direction =
      v >= 0.5
        ? "rose strongly"
        : v > 0.02
          ? "rose"
          : v <= -0.5
            ? "fell strongly"
            : v < -0.02
              ? "fell"
              : "was broadly flat";
    lines.push(
      `At ${label} after launch the price ${direction}: ${metric.display} from the launch-hour open.`,
    );
  }
  return lines;
}

export function volumeInterpretation(metrics: TokenMetrics, launchTs: number): string {
  const metric = metrics.volume_decay.metric;
  const c = metrics.volume_decay.components;
  if (metric.status !== "COMPUTED" || metric.value === null) {
    return `Trading volume decay is not measured (${metric.status_text}). Without a complete day 1 and day 7, Rigzy cannot say whether activity faded after launch.`;
  }
  const ratio = metric.value;
  const day1 = usd(c.v1);
  const day7 = usd(c.v7);
  const when =
    ratio < 0.5
      ? `Trading volume has declined significantly since launch: day 7 volume (${day1} on day 1 → ${day7} on day 7) is only ${metric.display} of day 1. That suggests reduced market activity a week after launch.`
      : ratio < 0.9
        ? `Trading volume declined after launch, from ${day1} on day 1 to ${day7} on day 7 (${metric.display} of day 1). Activity cooled, but a measurable market remained.`
        : ratio <= 1.1
          ? `Trading volume was broadly steady between day 1 (${day1}) and day 7 (${day7}), at ${metric.display} of day 1. There is no sign of the usual post-launch fade in this window.`
          : `Trading volume grew after launch, from ${day1} on day 1 to ${day7} on day 7 (${metric.display} of day 1). Activity built rather than faded in this window.`;
  void launchTs;
  return when;
}

export function inactivityInterpretation(metrics: TokenMetrics): string {
  const block = metrics.inactivity_24h;
  const metric = block.metric;
  if (metric.status !== "COMPUTED" || metric.value === null) {
    return `Inactivity in the first 24 hours is not measured (${metric.status_text}), so Rigzy cannot say whether trading was continuous or had quiet stretches.`;
  }
  const zero = block.zero_buckets ?? 0;
  const observed = block.observed_buckets ?? 0;
  if (zero === 0) {
    return `Trading was active in every observed hour of the first 24 hours (${zero} of ${observed} hourly buckets had zero volume). There were no completely quiet hours at the start.`;
  }
  const share = zero / Math.max(observed, 1);
  return share > 0.25
    ? `${zero} of ${observed} observed opening hours had zero volume (${metric.display}). Long quiet stretches right after launch suggest interest arrived in bursts rather than steadily.`
    : `${zero} of ${observed} observed opening hours had zero volume (${metric.display}). Trading was mostly continuous, with only short quiet stretches.`;
}

export function drawdownInterpretation(metrics: TokenMetrics): string {
  const block = metrics.max_drawdown;
  const metric = block.metric;
  if (metric.status !== "COMPUTED" || metric.value === null) {
    return `The largest fall from a peak is not measured (${metric.status_text}). Without it, Rigzy cannot say how far early holders were underwater at the worst point.`;
  }
  const fall = Math.abs(metric.value * 100).toFixed(1);
  const peak = formatUtc(block.peak_at);
  const trough = formatUtc(block.trough_at);
  return `From its highest close at ${peak} to its lowest close at ${trough} within the first week, the pool price fell ${fall}%. Buyers at the peak needed a recovery of that size just to break even.`;
}

export function rangeInterpretation(metrics: TokenMetrics): string {
  const block = metrics.intraday_range;
  const metric = block.metric;
  if (metric.status !== "COMPUTED" || metric.value === null) {
    return `The first-day price range is not measured (${metric.status_text}), so there is no high-to-low spread to report for day one.`;
  }
  const entry = block.entry;
  const high = block.high;
  const low = block.low;
  if (entry === null || high === null || low === null || entry <= 0) {
    return `The first-day range was ${metric.display} of the entry price, but the entry, high or low value is missing, so Rigzy does not express it as a multiple.`;
  }
  return `On day one the price ranged from ${(low / entry).toFixed(2)}× to ${(high / entry).toFixed(2)}× the entry open (${metric.display} high-to-low). A wide first-day range means early prices moved a lot and a single early quote says little.`;
}

export function volatilityInterpretation(metrics: TokenMetrics): string {
  const block = metrics.volatility;
  const metric = block.metric;
  if (metric.status !== "COMPUTED" || metric.value === null) {
    return `Hourly volatility on day one is not measured (${metric.status_text}), so Rigzy cannot say how jumpy hour-to-hour prices were.`;
  }
  const volPct = (metric.value * 100).toFixed(1);
  const level =
    metric.value >= 0.5
      ? "very jumpy"
      : metric.value >= 0.2
        ? "noticeably jumpy"
        : metric.value >= 0.05
          ? "moderately unsettled"
          : "comparatively steady";
  return `Hourly price moves on day one typically differed by about ${volPct}% (standard deviation over ${block.returns ?? "the measured"} hourly returns). That is ${level} for a new launch, where ${metric.display} is not annualised.`;
}

export function timeToPeakInterpretation(metrics: TokenMetrics): string {
  const block = metrics.time_to_peak;
  const metric = block.metric;
  if (metric.status !== "COMPUTED" || metric.value === null) {
    return `Time to the highest close is not measured (${metric.status_text}), so Rigzy cannot say whether the launch peaked immediately or built over days.`;
  }
  const when = block.peak_at ? ` at ${formatUtc(block.peak_at)}` : "";
  const timing =
    metric.value <= 3600
      ? "peaked within the first hour, which is consistent with launch-day excitement rather than sustained building"
      : metric.value <= 86400
        ? "peaked on day one"
        : metric.value <= 3 * 86400
          ? "peaked a few days after launch rather than at the open"
          : "peaked late in the first week, so the launch built over several days";
  return `The highest close in the first week came ${formatAge(metric.value)} after launch${when}. The token ${timing}.`;
}

export function flowInterpretation(flow: FlowBlock | null): string {
  if (!flow) return "No trading-flow block was returned for this token.";
  if (!flow.available) {
    return "No trading flow has been stored yet. Flow collection is forward-only, so activity before the first observation is not reconstructed.";
  }
  const h24 = flow.windows.h24;
  const reserve = flow.reserve;
  const parts: string[] = [];
  if (h24 && h24.buy_share !== null) {
    const sharePct = (h24.buy_share * 100).toFixed(1);
    parts.push(
      h24.buy_share > 0.55
        ? `Over the last 24 hours of stored flow, buyers drove ${sharePct}% of trades by count (${h24.buys ?? "—"} buys vs ${h24.sells ?? "—"} sells). Buying pressure was stronger than selling pressure in that window.`
        : h24.buy_share < 0.45
          ? `Over the last 24 hours of stored flow, sellers drove the count: buyers were ${sharePct}% of trades (${h24.buys ?? "—"} buys vs ${h24.sells ?? "—"} sells). That points to more exit trades than entry trades recently.`
          : `Over the last 24 hours of stored flow, buys and sells were balanced (buyers ${sharePct}% of trades; ${h24.buys ?? "—"} buys vs ${h24.sells ?? "—"} sells, ${h24.unique_traders ?? "—"} unique traders). Neither side dominated that window.`,
    );
  }
  if (reserve && reserve.change_ratio !== null) {
    parts.push(
      reserve.change_ratio < -0.1
        ? `The pool reserve has fallen ${(Math.abs(reserve.change_ratio) * 100).toFixed(1)}% since Rigzy first stored it (${usd(reserve.first_reserve_usd)} → ${usd(reserve.last_reserve_usd)}), so liquidity available to trade has shrunk.`
        : reserve.change_ratio > 0.1
          ? `The pool reserve has grown ${(reserve.change_ratio * 100).toFixed(1)}% since Rigzy first stored it (${usd(reserve.first_reserve_usd)} → ${usd(reserve.last_reserve_usd)}), so more liquidity is available than when collection began.`
          : `The pool reserve is broadly unchanged since Rigzy first stored it.`,
    );
  } else if (reserve) {
    parts.push(
      `Only one reserve observation exists so far (${usd(reserve.first_reserve_usd)} at ${formatUtc(reserve.first_observed_at)}), so no change can be measured yet.`,
    );
  }
  return parts.join(" ") || "Flow was stored, but the 24-hour window has no buy/sell split to interpret.";
}

export function crossPoolInterpretation(block: CrossPoolBlock | null): string {
  if (!block) return "No cross-pool block was returned for this token.";
  if (!block.available) {
    return "No cross-pool activity has been stored yet. Rigzy does not infer activity across pools before collection started.";
  }
  const head = block.windows.h24 ?? block.windows.h6 ?? block.windows.h1 ?? Object.values(block.windows)[0] ?? null;
  if (!head) return "Stored cross-pool windows have no headline total to interpret.";
  const win = crossWindowLabel(head.window);
  const parts: string[] = [];
  if (head.largest_pool_share !== null) {
    parts.push(
      head.largest_pool_share > 0.5
        ? `One pool accounts for ${(head.largest_pool_share * 100).toFixed(1)}% of the rolling ${win} volume at the latest observation, so trading is concentrated rather than spread across pools. The canonical-pool metrics still describe the launch pool alone.`
        : head.largest_pool_share >= 0.25
          ? `The largest pool holds ${(head.largest_pool_share * 100).toFixed(1)}% of the rolling ${win} volume at the latest observation — a clear leader, but other pools carry a meaningful share.`
          : `No single pool dominates: the largest holds only ${(head.largest_pool_share * 100).toFixed(1)}% of the rolling ${win} volume at the latest observation, so activity is spread across venues.`,
    );
  }
  parts.push(
    head.complete
      ? `All ${head.pools_total} known pools contributed to this observation (${formatUtc(head.observed_at)}).`
      : `${head.pools_observed} of ${head.pools_total} known pools contributed to this observation (${formatUtc(head.observed_at)}). Coverage is incomplete, so this rolling ${win} total is not token-wide.`,
  );
  if (head.canonical?.share_of_total !== null && head.canonical?.share_of_total !== undefined) {
    parts.push(`The launch pool contributed ${(head.canonical.share_of_total * 100).toFixed(1)}% of that total.`);
  }
  return parts.join(" ");
}

export function outcomeInterpretation(entry: OutcomeBenchmark): string {
  const fmt = (value: number | null): string => {
    if (value === null) return "—";
    if (entry.unit === "seconds") return formatAge(value);
    return pct(value);
  };
  if (entry.status === "COMPUTED" && entry.percentile !== null && entry.p50 !== null) {
    const p = Math.round(entry.percentile * 100);
    const vs =
      entry.percentile < 0.4
        ? "below the median of comparable launches at the same age"
        : entry.percentile > 0.6
          ? "above the median of comparable launches at the same age"
          : "close to the median of comparable launches at the same age";
    return `This token is performing ${vs}: its ${entry.label.toLowerCase()} is ${fmt(entry.value)} against a peer median of ${fmt(entry.p50)}, at the ${p}th percentile of ${entry.n_computed} measured peers.`;
  }
  if (entry.subject_status !== "COMPUTED") {
    return `${entry.label}: this token's own value is not measured (${entry.subject_status.replaceAll("_", " ").toLowerCase()}), so there is nothing to rank yet.`;
  }
  if (entry.status === "ACCUMULATING" || entry.status === "INSUFFICIENT_SAMPLE") {
    return `${entry.label}: this token measured ${fmt(entry.value)}, but only ${entry.n_computed} of the ${entry.peers_required} comparable launches needed are measured. Rigzy does not publish a percentile on a sample that small.`;
  }
  return `${entry.label}: no percentile is available (${entry.status.replaceAll("_", " ").toLowerCase()}).`;
}

export function cohortInterpretation(slot: BenchmarkSlot): string {
  const horizon = HORIZON_LABELS[slot.horizon] ?? slot.horizon;
  const snapshot = slot.snapshot;
  if (!snapshot) {
    return `No cohort snapshot exists at ${horizon.toLowerCase()}${slot.reason ? `: ${slot.reason}` : "."} Without peers, Rigzy cannot say whether this launch was typical.`;
  }
  if (snapshot.status !== "COMPUTED") {
    return `At ${horizon.toLowerCase()}, only ${snapshot.n_computed} of ${snapshot.peers_required} comparable launches are measured. The available history is insufficient to publish a reliable ${horizon.toLowerCase()} percentile.`;
  }
  const p = snapshot.percentile ?? 0;
  const pctile = Math.round(p * 100);
  const vs =
    p < 0.4
      ? "below most comparable launches"
      : p > 0.6
        ? "above most comparable launches"
        : "near the middle of comparable launches";
  return `At ${horizon.toLowerCase()}, this token ranks ${vs}: the ${pctile}th percentile of ${snapshot.n_computed} measured peers (level ${snapshot.level.toLowerCase().replaceAll("_", " ")}).`;
}

export type FindingKey =
  | "price"
  | "volume_decay"
  | "max_drawdown"
  | "outcome"
  | "cohort"
  | "time_to_peak"
  | "flow"
  | "inactivity"
  | "cross_pool";

export interface Finding {
  key: FindingKey;
  /** The exact benchmark entry behind this finding, when there is one. */
  sourceKey?: string;
  title: string;
  value: string;
  interpretation: string;
}

interface OutcomesLike {
  benchmarks: OutcomeBenchmark[];
}

/**
 * The lead findings: strongest computed signals first, honest gaps where they matter.
 * Priority follows analytical relevance: headline price move, post-launch volume fade,
 * peak drawdown, a published peer rank, then timing, flow, inactivity and cross-pool spread.
 */
export function keyFindings(
  metrics: TokenMetrics,
  flow: FlowBlock | null,
  crossPool: CrossPoolBlock | null,
  outcomes: OutcomesLike,
  benchmarks: BenchmarkSlot[],
): Finding[] {
  const findings: Finding[] = [];

  const price24 = metrics.price_change.horizons["24h"];
  if (price24 && price24.status === "COMPUTED") {
    const direction =
      price24.value > 0.02
        ? "Price was higher at 24 hours than at launch"
        : price24.value < -0.02
          ? "Price was lower at 24 hours than at launch"
          : "Price was broadly flat at 24 hours";
    findings.push({
      key: "price",
      title: direction,
      value: price24.display,
      interpretation: `From the launch-hour open, the price changed by ${price24.display} by the close of the 24-hour horizon. This is a measured move at a fixed horizon, not a forecast.`,
    });
  }

  const volumeMetric = metrics.volume_decay.metric;
  if (volumeMetric.status === "COMPUTED") {
    const ratio = volumeMetric.value;
    const title =
      ratio < 0.5
        ? "Trading volume faded sharply after launch"
        : ratio < 0.9
          ? "Trading volume declined after launch"
          : ratio <= 1.1
            ? "Trading volume held steady after launch"
            : "Trading volume grew after launch";
    findings.push({
      key: "volume_decay",
      title,
      value: volumeMetric.display ?? `${ratio.toFixed(2)}×`,
      interpretation: volumeInterpretation(metrics, 0),
    });
  }

  const drawdown = metrics.max_drawdown;
  if (drawdown.metric.status === "COMPUTED") {
    const fall = Math.abs(drawdown.metric.value);
    const title =
      fall >= 0.5
        ? "Price fell sharply from its peak"
        : fall >= 0.2
          ? "Price pulled back from its peak"
          : "Price held close to its peak";
    findings.push({
      key: "max_drawdown",
      title,
      value: drawdown.metric.display ?? `${(fall * 100).toFixed(1)}%`,
      interpretation: drawdownInterpretation(metrics),
    });
  }

  const firstOutcome = outcomes.benchmarks.find(
    (entry) => entry.status === "COMPUTED" && entry.percentile !== null,
  );
  if (firstOutcome && firstOutcome.percentile !== null) {
    const percentile = Math.round(firstOutcome.percentile * 100);
    const position =
      firstOutcome.percentile < 0.4
        ? "below most comparable launches"
        : firstOutcome.percentile > 0.6
          ? "above most comparable launches"
          : "near the middle of comparable launches";
    findings.push({
      key: "outcome",
      sourceKey: `outcome:${firstOutcome.key}`,
      title: `${firstOutcome.label} ranks ${position}`,
      value: `${percentile}th percentile`,
      interpretation: outcomeInterpretation(firstOutcome),
    });
  }

  const computedCohort = benchmarks.find((slot) => slot.snapshot?.status === "COMPUTED");
  if (computedCohort?.snapshot && computedCohort.snapshot.percentile !== null) {
    findings.push({
      key: "cohort",
      sourceKey: `cohort:${computedCohort.horizon}`,
      title: `Ranked among comparable launches at ${(HORIZON_LABELS[computedCohort.horizon] ?? computedCohort.horizon).toLowerCase()}`,
      value: computedCohort.snapshot.percentile_display ?? `${Math.round(computedCohort.snapshot.percentile * 100)}th percentile`,
      interpretation: cohortInterpretation(computedCohort),
    });
  }

  const ttp = metrics.time_to_peak;
  if (ttp.metric.status === "COMPUTED") {
    const seconds = ttp.metric.value;
    const title =
      seconds <= 3600
        ? "The launch price peaked within the first hour"
        : seconds <= 86400
          ? "The launch price peaked on day one"
          : seconds <= 3 * 86400
            ? "The launch price peaked a few days after launch"
            : "The launch price peaked late in the first week";
    findings.push({
      key: "time_to_peak",
      title,
      value: ttp.metric.display ?? formatAge(seconds),
      interpretation: timeToPeakInterpretation(metrics),
    });
  }

  const h24 = flow?.windows.h24;
  if (flow?.available && h24 && h24.buy_share !== null) {
    const share = h24.buy_share;
    const title =
      share > 0.55
        ? "Buyers outnumbered sellers at the last observation"
        : share < 0.45
          ? "Sellers outnumbered buyers at the last observation"
          : "Buying and selling were balanced at the last observation";
    findings.push({
      key: "flow",
      title,
      value: `${(share * 100).toFixed(1)}% buys`,
      interpretation: flowInterpretation(flow),
    });
  }

  const inactivity = metrics.inactivity_24h;
  if (inactivity.metric.status === "COMPUTED") {
    const zero = inactivity.zero_buckets ?? 0;
    const observed = inactivity.observed_buckets ?? 0;
    const title =
      zero === 0
        ? "Trading was active in every opening hour"
        : zero / Math.max(observed, 1) > 0.25
          ? "Opening hours included long quiet stretches"
          : "Opening hours were mostly continuous";
    findings.push({
      key: "inactivity",
      title,
      value: inactivity.metric.display ?? `${zero} of ${observed} hours`,
      interpretation: inactivityInterpretation(metrics),
    });
  }

  if (crossPool?.available) {
    const head = crossPool.windows.h24 ?? crossPool.windows.h6 ?? crossPool.windows.h1 ?? Object.values(crossPool.windows)[0] ?? null;
    if (head) {
      const win = crossWindowLabel(head.window);
      const title =
        head.largest_pool_share !== null && head.largest_pool_share > 0.5
          ? "Trading is concentrated in one pool"
          : head.largest_pool_share !== null && head.largest_pool_share >= 0.25
            ? "One pool leads cross-pool trading"
            : "Cross-pool trading is spread across venues";
      const value =
        head.largest_pool_share !== null
          ? `${(head.largest_pool_share * 100).toFixed(1)}% in largest pool`
          : `${head.pools_observed} of ${head.pools_total} pools contributed`;
      findings.push({
        key: "cross_pool",
        title: `${title} (rolling ${win} volume)`,
        value,
        interpretation: crossPoolInterpretation(crossPool),
      });
    }
  }

  return findings.slice(0, 3);
}
