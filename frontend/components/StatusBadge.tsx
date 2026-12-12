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
  onIvory = false,
}: {
  status: string;
  label?: string;
  /** True when the badge sits on an ivory pane, where bright tones need darkening. */
  onIvory?: boolean;
}) {
  const tone = TONE[status] ?? styles.gap;
  return (
    <span className={`mono ${styles.badge} ${tone} ${onIvory ? styles.onIvory : ""}`}>
      <span className={styles.cell} aria-hidden="true" />
      {label ?? status.replaceAll("_", " ").toLowerCase()}
    </span>
  );
}
