import Link from "next/link";

import { HeroVideo } from "@/components/HeroVideo";
import { MetricTile } from "@/components/MetricTile";
import { SearchForm } from "@/components/SearchForm";
import { CohortDiagram, ClockDiagram, PoolDiagram, VolumeDiagram } from "@/components/VisualAssets";
import { DataAttribution } from "@/components/DataAttribution";
import { getToken, getTokenMetrics, type TokenDetail, type TokenMetrics } from "@/lib/api";
import { formatAge, formatCount, formatDateUtc } from "@/lib/format";
import { volumeInterpretation } from "@/lib/interpret";

import styles from "./page.module.css";

export const revalidate = 60;

const BONK_MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263";

function usd(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (Math.abs(value) >= 1_000_000) return `$${(value / 1_000_000).toFixed(2)}M`;
  if (Math.abs(value) >= 1_000) return `$${(value / 1_000).toFixed(1)}K`;
  return `$${value.toFixed(2)}`;
}

interface PreviewData {
  token: TokenDetail;
  metrics: TokenMetrics;
}

async function loadPreview(): Promise<PreviewData | null> {
  try {
    const [token, metrics] = await Promise.all([getToken(BONK_MINT), getTokenMetrics(BONK_MINT)]);
    return { token, metrics };
  } catch {
    return null;
  }
}

function VolumeBars({ metrics }: { metrics: TokenMetrics }) {
  const c = metrics.volume_decay.components;
  const v1 = typeof c.v1 === "number" ? c.v1 : null;
  const v7 = typeof c.v7 === "number" ? c.v7 : null;
  const metric = metrics.volume_decay.metric;

  if (metric.status !== "COMPUTED" || v1 === null || v7 === null || v1 <= 0 || v7 < 0) {
    return (
      <div className={styles.previewChart}>
        <p className={styles.previewChartTitle}>Day 1 vs day 7 trading volume (USD)</p>
        <p className={styles.previewReading}>
          Day 7 volume is not measured yet ({metric.status_text}), so no bars are drawn.
        </p>
      </div>
    );
  }

  const max = Math.max(v1, v7, 1);
  const height = 82;
  const h1 = Math.max(2, (v1 / max) * height);
  const h7 = Math.max(2, (v7 / max) * height);

  return (
    <div className={styles.previewChart}>
      <p className={styles.previewChartTitle}>Day 1 vs day 7 trading volume (USD)</p>
      <svg
        viewBox="0 0 320 132"
        role="img"
        aria-label={`Bar chart of daily trading volume: day 1 is ${usd(v1)}, day 7 is ${usd(v7)}.`}
      >
        <line x1="12" y1="100" x2="308" y2="100" stroke="var(--line-strong)" strokeWidth="1" />
        <rect x="66" y={100 - h1} width="68" height={h1} rx="3" fill="var(--accent)">
          <title>{`Day 1: ${usd(v1)}`}</title>
        </rect>
        <rect x="186" y={100 - h7} width="68" height={h7} rx="3" fill="#c7c2b1">
          <title>{`Day 7: ${usd(v7)}`}</title>
        </rect>
        <text x="100" y="116" textAnchor="middle" fill="var(--muted)" fontSize="11">Day 1</text>
        <text x="220" y="116" textAnchor="middle" fill="var(--muted)" fontSize="11">Day 7</text>
        <text x="100" y={94 - h1} textAnchor="middle" fill="var(--ink)" fontSize="12" fontWeight="700">{usd(v1)}</text>
        <text x="220" y={94 - h7} textAnchor="middle" fill="var(--ink)" fontSize="12" fontWeight="700">{usd(v7)}</text>
        <text x="12" y="10" fill="var(--muted)" fontSize="10">USD volume</text>
      </svg>
    </div>
  );
}

export default async function HomePage() {
  const preview = await loadPreview();

  return (
    <main className={styles.page}>
      <section className={styles.hero} id="analyse" aria-labelledby="hero-title">
        <div className={styles.heroMedia} aria-hidden="true">
          <HeroVideo className={styles.heroVideo} />
          <div className={styles.heroVeil} />
        </div>

        <div className={`shell ${styles.heroInner}`}>
          <h1 id="hero-title" className={styles.headline}>
            <span className={styles.headlineLine}>Less hype.</span>
            <span className={`${styles.headlineLine} ${styles.headlineItalic}`}>More evidence.</span>
          </h1>
          <p className={styles.heroLede}>
            Understand how Solana launches actually perform. Compare early market behaviour
            against launches at the same stage.
          </p>
          <div className={styles.heroSearch}>
            <SearchForm variant="hero" />
          </div>
          <p className={styles.heroSample}>
            Or start with the live sample: <Link href={`/token/${BONK_MINT}`}>BONK report</Link>
          </p>
        </div>

        <div className={styles.heroIndexBar}>
          <div className={`shell ${styles.heroIndex}`}>
            <span>Canonical launch pool</span>
            <span>Same-age cohorts</span>
            <span>Every value carries its status</span>
          </div>
        </div>
      </section>

      <section className={`shell ${styles.capabilities}`} aria-labelledby="capabilities-title">
        <div className={styles.capabilitiesHead}>
          <h2 id="capabilities-title" className={styles.h2}>
            What Rigzy does
          </h2>
          <p>
            One measured view of a Solana launch: where it started, how it traded, and how it
            compares with launches at the same stage.
          </p>
        </div>
        <ol className={styles.capabilityGrid}>
          <li>
            <span className={styles.capabilityIndex} aria-hidden="true">01</span>
            <h3>Token discovery</h3>
            <p>Enter any Solana mint. Rigzy finds the launch, resolves its pools and reports what it found.</p>
          </li>
          <li>
            <span className={styles.capabilityIndex} aria-hidden="true">02</span>
            <h3>Liquidity pool resolution</h3>
            <p>The earliest usable pool becomes the canonical launch pool. Other pools stay in a separate cross-pool view.</p>
          </li>
          <li>
            <span className={styles.capabilityIndex} aria-hidden="true">03</span>
            <h3>Early price and volume performance</h3>
            <p>Price change at 1, 6, 24 hours and 7 days, plus day 7 trading volume against day 1.</p>
          </li>
          <li>
            <span className={styles.capabilityIndex} aria-hidden="true">04</span>
            <h3>Trading activity and inactivity</h3>
            <p>Rolling buys and sells, unique traders, and the hours in the first day with zero volume.</p>
          </li>
          <li>
            <span className={styles.capabilityIndex} aria-hidden="true">05</span>
            <h3>Historical launch comparisons</h3>
            <p>Outcomes ranked against launches at the same age, with the peer count and comparison level stated.</p>
          </li>
        </ol>
      </section>

      <section className={`shell ${styles.sample}`} aria-labelledby="sample-title">
        <div className={styles.sampleIntro}>
          <h2 id="sample-title" className={styles.h2}>
            A real report, not a mockup.
          </h2>
          <p>
            BONK, measured from its earliest launch pool, with the sample size and status behind
            each value. The same report opens for any mint you enter.
          </p>
          <Link className={styles.textLink} href={`/token/${BONK_MINT}`}>
            Open the full BONK report
            <span aria-hidden="true"> →</span>
          </Link>
        </div>

        <aside className={`${styles.preview} rise`} aria-label="Live BONK sample report preview">
          <div className={styles.previewBar}>
            <span className={styles.previewBrand}>Rigzy report preview</span>
            <span className={styles.previewLive}>Live public API data</span>
          </div>
          {preview ? (
            <>
              <div className={styles.previewBody}>
                <div className={styles.previewHead}>
                  <div>
                    <p className={styles.previewSymbol}>{preview.token.token.symbol ?? "BONK"}</p>
                    <p className={styles.previewName}>
                      {preview.token.token.name ?? "Bonk"} · launched{" "}
                      {formatDateUtc(preview.token.token.launch_at)} · age{" "}
                      {formatAge(preview.token.token.age_seconds)}
                    </p>
                  </div>
                  <span className={styles.previewBadge}>
                    {preview.token.history.complete ? "History complete" : "History incomplete"}
                  </span>
                </div>

                <VolumeBars metrics={preview.metrics} />
                <p className={styles.previewReading}>
                  {volumeInterpretation(preview.metrics, preview.token.token.launch_ts)}
                </p>

                <div className={styles.previewGrid}>
                  <MetricTile
                    bare
                    label="Volume decay, day 7 vs day 1"
                    metric={preview.metrics.volume_decay.metric}
                    tone="neutral"
                  />
                  <MetricTile
                    bare
                    label="Largest fall from a peak"
                    metric={preview.metrics.max_drawdown.metric}
                  />
                  <MetricTile
                    bare
                    label="Time to the highest close"
                    metric={preview.metrics.time_to_peak.metric}
                    tone="neutral"
                  />
                  <MetricTile
                    bare
                    label="Price change, 1 hour"
                    metric={preview.metrics.price_change.horizons["1h"]}
                  />
                </div>
                <p className={styles.previewPools}>
                  {formatCount(preview.token.pools.total)} known pools · canonical pool{" "}
                  {preview.token.canonical_pool?.dex ?? "not resolved"}
                </p>
              </div>
              <div className={styles.previewFoot}>
                <Link href={`/token/${BONK_MINT}`}>Open the full BONK report</Link>
                <DataAttribution className={styles.previewAttribution} />
              </div>
            </>
          ) : (
            <div className={styles.previewBody}>
              <p className={styles.previewChartTitle}>Live preview is not available.</p>
              <p className={styles.previewReading}>
                The Rigzy API did not answer when this page was built. No sample values are shown
                in place of real data.
              </p>
              <div className={styles.previewFoot}>
                <Link href={`/token/${BONK_MINT}`}>Try the BONK report</Link>
                <DataAttribution className={styles.previewAttribution} />
              </div>
            </div>
          )}
        </aside>
      </section>

      <section className={`shell ${styles.section}`} aria-labelledby="problem">
        <h2 id="problem" className={styles.h2}>
          One number is not a launch analysis.
        </h2>
        <div className={styles.problemRows}>
          <div>
            <h3>Pools are not the launch</h3>
            <p>
              A mint can trade on many pools that open at different times. Mixing them hides when
              trading actually started.
            </p>
          </div>
          <div>
            <h3>Missing is not zero</h3>
            <p>
              An open horizon, a gap in candles, or a thin peer group has a reason. Reporting it as
              zero invents information.
            </p>
          </div>
          <div>
            <h3>A number needs a sample</h3>
            <p>
              A percentile means little when only three similar launches exist. Rigzy states the
              peer count and the comparison level.
            </p>
          </div>
        </div>
      </section>

      <section
        className={`shell ${styles.section}`}
        id="how-it-works"
        aria-labelledby="how-it-works-title"
      >
        <h2 id="how-it-works-title" className={styles.h2}>
          How Rigzy measures a launch
        </h2>
        <div className={styles.featureRows}>
          <article className={styles.feature}>
            <div>
              <h3>One launch pool, one clock</h3>
              <p>
                Core metrics use the earliest canonical launch pool only. Activity across all known
                pools is a separate, labelled view and is never folded into a single-pool metric.
              </p>
            </div>
            <figure className={styles.spark}>
              <PoolDiagram />
              <figcaption>
                Many pools can exist for one mint. The earliest canonical pool is the measured one.
              </figcaption>
            </figure>
          </article>

          <article className={styles.feature}>
            <div>
              <h3>Fixed horizons from the launch hour</h3>
              <p>
                Price change is measured from the launch-hour open to the close of the bucket at
                exactly one hour, six hours, 24 hours and seven days. An open horizon is reported
                as not yet available.
              </p>
            </div>
            <figure className={styles.spark}>
              <ClockDiagram />
              <figcaption>
                Every horizon shares the same open. A bucket that has not closed stays missing.
              </figcaption>
            </figure>
          </article>

          <article className={styles.feature}>
            <div>
              <h3>Volume after launch is measured, not assumed</h3>
              <p>
                Rigzy compares day 1 volume with day 7 volume from stored candles. If either day is
                incomplete, the decay ratio is not computed.
              </p>
            </div>
            <figure className={styles.spark}>
              <VolumeDiagram />
              <figcaption>
                Day 7 volume divided by day 1 volume shows whether activity faded or held.
              </figcaption>
            </figure>
          </article>

          <article className={styles.feature}>
            <div>
              <h3>Peers with a stated level</h3>
              <p>
                Peers share the launch day, DEX and quote asset. When that group is too thin, the
                comparison widens in a fixed order, and the level used is printed next to the
                percentile. Below 20 comparable launches, no percentile is published.
              </p>
            </div>
            <figure className={styles.spark}>
              <CohortDiagram />
              <figcaption>
                The band shows the middle half of peers. The line marks the peer median.
              </figcaption>
            </figure>
          </article>
        </div>
      </section>

      <section
        className={`shell ${styles.section}`}
        id="benchmarking"
        aria-labelledby="benchmarking-title"
      >
        <h2 id="benchmarking-title" className={styles.h2}>
          How the benchmark works
        </h2>
        <ol className={styles.list}>
          <li>
            <div>
              <h3>Find the canonical pool</h3>
              <p>
                Rigzy lists the pools for the mint and picks the earliest usable launch pool. Other
                pools are kept for the cross-pool view.
              </p>
            </div>
          </li>
          <li>
            <div>
              <h3>Measure from stored candles</h3>
              <p>
                Hourly and daily candles give price change, volume decay, drawdown, range and time
                to peak. Each value carries a status and the time it was measured to.
              </p>
            </div>
          </li>
          <li>
            <div>
              <h3>Compare at the same age</h3>
              <p>
                Rigzy ranks each measured outcome against launches at the same age. The page shows
                the peer count, the quartiles and the comparison level beside the percentile.
              </p>
            </div>
          </li>
        </ol>
      </section>

      <section
        className={`shell ${styles.section}`}
        id="methodology"
        aria-labelledby="methodology-title"
      >
        <div className={styles.methodHead}>
          <h2 id="methodology-title" className={styles.h2}>
            What this is not
          </h2>
          <p>
            Rigzy reports measured values and their statuses. It does not fill gaps with estimates,
            scores or predictions.
          </p>
        </div>
        <div className={styles.ledger}>
          <ul>
            <li>No back-filled liquidity history. The reserve series starts at the first observation.</li>
            <li>No per-trade history. Buy and sell counts are the feed&apos;s rolling windows, recorded forward only.</li>
            <li>No complete cross-pool total when a known pool was never observed. The page says so.</li>
          </ul>
          <ul>
            <li>No seven-day value before the bucket closes.</li>
            <li>No percentile published from fewer than 20 measured peers.</li>
            <li>No prediction, score or price target.</li>
          </ul>
          <ul>
            <li>No invented series when the provider holds no data for the launch window.</li>
            <li>No silent fallback: every missing value prints its reason.</li>
            <li>No mixing of canonical-pool metrics and cross-pool activity.</li>
          </ul>
        </div>
      </section>

      <section className={`shell ${styles.finalCta}`} aria-labelledby="final-cta">
        <h2 id="final-cta">Start with a mint address.</h2>
        <p>
          Search any Solana mint. If Rigzy has not observed it, the API tries on-demand discovery
          and reports exactly what it found.
        </p>
        <div className={styles.finalSearch}>
          <SearchForm variant="compact" id="mint-footer" />
        </div>
        <p className={styles.finalLink}>
          Or open the live sample: <Link href={`/token/${BONK_MINT}`}>BONK report</Link>
        </p>
      </section>
    </main>
  );
}
