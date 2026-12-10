import { SearchForm } from "@/components/SearchForm";

import styles from "./page.module.css";

export const revalidate = 60;

export default function HomePage() {
  return (
    <main>
      <section className={`shell ${styles.hero}`}>
        <p className="eyebrow">Solana launch intelligence</p>
        <h1 className={styles.title}>
          Every launch, measured against launches like it.
        </h1>
        <p className={styles.lede}>
          Rigzy reads on-chain candles and compares a token with launches from the same period and
          pool type. It shows the number, the sample size and the reason when a number does not
          exist.
        </p>
        <div className={styles.search}>
          <SearchForm autoFocus />
        </div>
      </section>

      <hr className="rule" />

      <section className={`shell ${styles.steps}`} aria-labelledby="how">
        <div>
          <p className="eyebrow">Method</p>
          <h2 id="how" className={styles.h2}>
            How Rigzy benchmarks a launch
          </h2>
        </div>
        <ol className={styles.list}>
          <li>
            <span className={styles.num}>01</span>
            <div>
              <h3>One canonical launch pool</h3>
              <p>
                A mint can have many pools. Rigzy measures the earliest canonical launch pool and
                never aggregates pools into one number.
              </p>
            </div>
          </li>
          <li>
            <span className={styles.num}>02</span>
            <div>
              <h3>A fixed launch clock</h3>
              <p>
                Price change is measured from the launch-hour open to the close of the bucket at
                exactly one hour, six hours, 24 hours and seven days. A horizon that has not
                closed is reported as not yet available, never as zero.
              </p>
            </div>
          </li>
          <li>
            <span className={styles.num}>03</span>
            <div>
              <h3>Peers with a stated level</h3>
              <p>
                Peers share the launch day, DEX and quote asset. When that is too thin the
                comparison widens in a fixed order, and the level actually used is printed next to
                the percentile. Below 20 comparable launches no percentile is published.
              </p>
            </div>
          </li>
        </ol>
      </section>

      <hr className="rule" />

      <section className={`shell ${styles.limits}`} aria-labelledby="not">
        <div>
          <p className="eyebrow">Scope</p>
          <h2 id="not" className={styles.h2}>
            What this is not
          </h2>
        </div>
        <ul className={styles.limitsList}>
          <li>No liquidity history. There is no reserve series, so liquidity is never a metric or a peer key.</li>
          <li>No buy and sell split. The source does not give a reliable split for a whole cohort.</li>
          <li>No predictions or scores. Only measured values and their statuses.</li>
          <li>No seven-day value before day eight, because that bucket has not closed.</li>
          <li>No cross-pool total. Volume decay is measured on the canonical launch pool only.</li>
        </ul>
      </section>
    </main>
  );
}
