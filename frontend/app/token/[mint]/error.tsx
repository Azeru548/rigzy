"use client";

import Link from "next/link";
import { useEffect } from "react";

import styles from "./token.module.css";

export default function TokenError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className={`shell ${styles.state}`} role="alert">
      <p className="eyebrow">Read error</p>
      <h1 className={styles.stateTitle}>The launch data could not be read.</h1>
      <p className={styles.stateBody}>
        The API did not answer, or it returned an error. This page is not showing an empty result:
        nothing was invented to replace it.
      </p>
      <div style={{ display: "flex", gap: 16, marginTop: 24, alignItems: "center" }}>
        <button
          type="button"
          onClick={reset}
          style={{
            padding: "10px 16px",
            background: "var(--text)",
            color: "#111",
            border: 0,
            borderRadius: 6,
            fontWeight: 600,
            cursor: "pointer",
          }}
        >
          Try again
        </button>
        <Link className={styles.back} href="/">
          Back to search
        </Link>
      </div>
      {error.digest ? <p className={`mono ${styles.stateMint}`}>Reference {error.digest}</p> : null}
    </main>
  );
}
