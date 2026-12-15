import styles from "./token.module.css";

export default function LoadingToken() {
  return (
    <main className={`shell ${styles.page}`} aria-busy="true" aria-live="polite">
      <p className={styles.back}>← Rigzy</p>
      <div className={styles.identity}>
        <h1 className={styles.symbol}>Loading launch…</h1>
        <p className={styles.name}>
          If Rigzy has not seen this mint before, it now asks the data provider for the launch
          pools, selects the canonical pool, and collects the available candles. That first
          lookup can take a few seconds. Nothing is estimated while it runs.
        </p>
      </div>
      <div className={styles.grid} style={{ marginTop: 24 }}>
        {[0, 1, 2, 3].map((index) => (
          <div
            key={index}
            style={{
              height: 148,
              background: "var(--surface)",
              border: "1px solid var(--line)",
              borderRadius: 10,
            }}
          />
        ))}
      </div>
    </main>
  );
}
