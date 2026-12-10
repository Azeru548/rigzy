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
      <div className={styles.stateActions}>
        <button type="button" onClick={reset} className={styles.stateButton}>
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
