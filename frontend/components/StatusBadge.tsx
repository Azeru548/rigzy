import styles from "./StatusBadge.module.css";

const TONE: Record<string, string> = {
  COMPUTED: styles.ok,
  RESOLVED: styles.ok,
  OBSERVING: styles.wait,
  DISCOVERED: styles.wait,
  NOT_YET_ELAPSED: styles.wait,
  INSUFFICIENT_WINDOW: styles.wait,
  GAP: styles.gap,
  UNAVAILABLE: styles.gap,
  UNDEFINED_BASIS: styles.gap,
  NOT_COMPUTABLE_NO_DAY1_VOLUME: styles.gap,
  INSUFFICIENT_SAMPLE: styles.wait,
  ACCUMULATING: styles.wait,
};

export function StatusBadge({
  status,
  label,
}: {
  status: string;
  label?: string;
}) {
  const tone = TONE[status] ?? styles.gap;
  return (
    <span className={`${styles.badge} ${tone}`}>
      <span className={styles.cell} aria-hidden="true" />
      {label ?? status.replaceAll("_", " ").toLowerCase()}
    </span>
  );
}
