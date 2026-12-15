import styles from "./token.module.css";

export default function LoadingToken() {
  return (
    <main className={`shell ${styles.page}`} aria-busy="true" aria-live="polite">
      <p className={styles.back}>← Rigzy</p>
      <div className={styles.loadingBlock}>
        <h1 className={styles.loadingTitle}>Loading launch…</h1>
        <p className={styles.loadingText}>
          If Rigzy has not seen this mint before, it asks the data provider for the launch pools,
          selects the canonical pool, and collects the available candles. That first lookup can
          take a few seconds. Nothing is estimated while it runs.
        </p>
      </div>
      <div className={styles.loadingGrid} aria-hidden="true">
        {[0, 1, 2].map((index) => (
          <div key={index} className={styles.loadingBar} />
        ))}
      </div>
    </main>
  );
}
