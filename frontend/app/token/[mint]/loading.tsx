import styles from "./token.module.css";

export default function LoadingToken() {
  return (
    <main className={`shell ${styles.page}`} aria-busy="true" aria-live="polite">
      <p className={styles.back}>← Rigzy</p>
      <div className={styles.identity}>
        <p className="eyebrow">Reading the database</p>
        <h1 className={styles.symbol}>Loading launch…</h1>
        <p className={styles.name}>
          Values and statuses come from persisted candles. Nothing is estimated while this page loads.
        </p>
      </div>
      <div className={styles.grid} style={{ marginTop: 44 }}>
        {[0, 1, 2, 3].map((index) => (
          <div
            key={index}
            style={{
              height: 148,
              background: "var(--surface)",
              border: "1px solid var(--line)",
              borderRadius: 6,
            }}
          />
        ))}
      </div>
    </main>
  );
}
