import type { BenchmarkSlot } from "@/lib/api";
import { describeLevel, formatUtc, positionInRange } from "@/lib/format";

import { StatusBadge } from "./StatusBadge";
import styles from "./CohortPanel.module.css";

function asPercent(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

function Bar({ slot }: { slot: BenchmarkSlot }) {
  const snapshot = slot.snapshot;
  if (!snapshot || !snapshot.quartiles) return null;

  const { min, max, p25, p75, p50 } = snapshot.quartiles;
  if (min === null || max === null) return null;

  const markerAt = positionInRange(snapshot.subject_value, min, max);
  const bandLeft = positionInRange(p25, min, max);
  const bandRight = positionInRange(p75, min, max);
  const midAt = positionInRange(p50, min, max);

  if (markerAt === null || bandLeft === null || bandRight === null || midAt === null) return null;

  return (
    <div className={styles.chart}>
      <div className={styles.axis}>
        <span>{asPercent(min)}</span>
        <span>{asPercent(max)}</span>
      </div>
      <div
        className={styles.track}
        role="meter"
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={snapshot.subject_value ?? undefined}
        aria-label={`This launch against the comparable range, ${asPercent(min)} to ${asPercent(max)}`}
      >
        <div
          className={styles.band}
          style={{ left: `${bandLeft * 100}%`, width: `${Math.max(2, (bandRight - bandLeft) * 100)}%` }}
        />
        <div className={styles.mid} style={{ left: `${midAt * 100}%` }} />
        <div className={styles.marker} style={{ left: `${markerAt * 100}%` }} />
      </div>
      <p className={styles.legend}>
        Band is the middle half of comparable launches (p25 to p75); the line is the median.
      </p>
    </div>
  );
}

function SnapshotBody({ slot }: { slot: BenchmarkSlot }) {
  const snapshot = slot.snapshot;
  if (!snapshot) {
    return <p className={styles.reason}>{slot.reason ?? "No benchmark exists for this horizon."}</p>;
  }

  if (snapshot.status !== "COMPUTED") {
    return (
      <div>
        <p className={styles.reason}>
          {slot.reason ??
            (snapshot.status === "ACCUMULATING"
              ? "Waiting for enough mature seven-day observations."
              : "Not enough comparable launches to publish a percentile.")}
        </p>
        <div className={styles.progress}>
          <div className={styles.progressTrack}>
            <div
              className={styles.progressFill}
              style={{ width: `${Math.min(100, (snapshot.n_computed / snapshot.peers_required) * 100)}%` }}
            />
          </div>
          <span className={`mono ${styles.progressLabel}`}>
            {snapshot.n_computed} of {snapshot.peers_required} launches
          </span>
        </div>
        <p className={styles.meta}>
          {snapshot.n_peers} launches in the cell, of which {snapshot.n_computed} have a measured
          value.
        </p>
      </div>
    );
  }

  return (
    <div>
      <div className={styles.scoreRow}>
        <div>
          <span className={`mono ${styles.percentile}`}>{snapshot.percentile_display}</span>
          <span className={styles.percentileUnit}>percentile</span>
        </div>
        <dl className={styles.quartiles}>
          <div>
            <dt>p25</dt>
            <dd className="mono">{asPercent(snapshot.quartiles?.p25 ?? null)}</dd>
          </div>
          <div>
            <dt>median</dt>
            <dd className="mono">{asPercent(snapshot.quartiles?.p50 ?? null)}</dd>
          </div>
          <div>
            <dt>p75</dt>
            <dd className="mono">{asPercent(snapshot.quartiles?.p75 ?? null)}</dd>
          </div>
          <div>
            <dt>p90</dt>
            <dd className="mono">{asPercent(snapshot.quartiles?.p90 ?? null)}</dd>
          </div>
        </dl>
      </div>

      <Bar slot={slot} />

      <p className={styles.meta}>
        {snapshot.n_computed} comparable launches of {snapshot.n_peers} in the cell · level{" "}
        {snapshot.level} · snapshot {formatUtc(snapshot.snapshot_at)}
      </p>
      <p className={styles.meta}>{describeLevel(snapshot.level, snapshot.window_start, snapshot.window_end)}</p>
      {Object.keys(snapshot.excluded_by_status).length > 0 ? (
        <p className={styles.meta}>
          Kept out of the distribution:{" "}
          {Object.entries(snapshot.excluded_by_status)
            .map(([status, count]) => `${count} ${status.replaceAll("_", " ").toLowerCase()}`)
            .join(", ")}
          .
        </p>
      ) : null}
    </div>
  );
}

export function CohortPanel({ slots }: { slots: BenchmarkSlot[] }) {
  return (
    <div className={styles.panel}>
      {slots.map((slot) => (
        <article key={slot.horizon} className={styles.row}>
          <header className={styles.rowHead}>
            <h3 className={styles.horizon}>{slot.horizon}</h3>
            {slot.snapshot ? (
              <StatusBadge status={slot.snapshot.status} />
            ) : (
              <StatusBadge status={slot.metric_status} label="no benchmark" />
            )}
          </header>
          <SnapshotBody slot={slot} />
        </article>
      ))}
    </div>
  );
}
