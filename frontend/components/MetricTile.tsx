import { formatUtc } from "@/lib/format";
import type { Metric } from "@/lib/api";

import { StatusBadge } from "./StatusBadge";
import styles from "./MetricTile.module.css";

interface MetricTileProps {
  label: string;
  metric: Metric;
  /** "movement" colours a computed value by sign; "neutral" never does. */
  tone?: "movement" | "neutral";
  detail?: string;
}

export function MetricTile({ label, metric, tone = "movement", detail }: MetricTileProps) {
  const computed = metric.status === "COMPUTED";
  const valueClass =
    !computed || tone === "neutral"
      ? styles.neutralValue
      : metric.value > 0
        ? styles.positive
        : metric.value < 0
          ? styles.negative
          : styles.neutralValue;

  return (
    <div className={styles.tile}>
      <div className={styles.head}>
        <span className={styles.label}>{label}</span>
        <StatusBadge status={metric.status} />
      </div>

      <div className={`mono ${styles.value} ${valueClass}`}>
        {computed ? metric.display : metric.status_text}
      </div>

      <p className={styles.meta}>
        {computed && metric.bucket_at ? `Measured to ${formatUtc(metric.bucket_at)}` : detail ?? ""}
      </p>

      {metric.note ? <p className={styles.note}>{metric.note}</p> : null}
    </div>
  );
}
