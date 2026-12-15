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
  /** The one ivory reversed plate on the rack. */
  reversed?: boolean;
}

export function MetricTile({ label, metric, tone = "movement", detail, reversed = false }: MetricTileProps) {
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
    <div className={`${styles.tile} ${reversed ? styles.reversed : ""}`} tabIndex={0} title={`${label}: ${computed ? metric.display : metric.status_text}`}>
      <div className={styles.head}>
        <span className={styles.label}>{label}</span>
        <StatusBadge status={metric.status} onIvory={reversed} />
      </div>

      <div className={`mono ${styles.value} ${computed ? "" : styles.valueStatus} ${valueClass}`}>
        {computed ? metric.display : metric.status_text}
      </div>

      <p className={styles.meta}>
        {computed && metric.bucket_at ? `Measured to ${formatUtc(metric.bucket_at)}` : detail ?? ""}
      </p>

      {metric.note ? <p className={styles.note}>{metric.note}</p> : null}
    </div>
  );
}
