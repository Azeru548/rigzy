import styles from "./StatusBadge.module.css";

const TONE: Record<string, string> = {
  COMPUTED: styles.ok,
  NOT_YET_ELAPSED: styles.wait,
  INSUFFICIENT_WINDOW: styles.wait,
  GAP: styles.gap,
  UNAVAILABLE: styles.gap,
  UNDEFINED_BASIS: styles.gap,
  NOT_COMPUTABLE_NO_DAY1_VOLUME: styles.gap,
  INSUFFICIENT_SAMPLE: styles.wait,
  ACCUMULATING: styles.wait,
};

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  return (
    <span className={`mono ${styles.badge} ${TONE[status] ?? styles.gap}`}>
      {label ?? status.replaceAll("_", " ").toLowerCase()}
    </span>
  );
}
