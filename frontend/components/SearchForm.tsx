"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { isValidMint } from "@/lib/format";

import styles from "./SearchForm.module.css";

export function SearchForm({ autoFocus = false }: { autoFocus?: boolean }) {
  const router = useRouter();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const mint = value.trim();

    if (mint.length === 0) {
      setError("Enter a Solana mint address.");
      return;
    }
    if (!isValidMint(mint)) {
      setError("That is not a base58 Solana mint address. It is 32 to 44 characters, without 0, O, I or l.");
      return;
    }

    setError(null);
    router.push(`/token/${mint}`);
  }

  return (
    <form className={styles.form} onSubmit={submit} noValidate>
      <label className={styles.label} htmlFor="mint">
        Solana mint address
      </label>
      <div className={styles.row}>
        <input
          id="mint"
          name="mint"
          className={`mono ${styles.input}`}
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
            if (error) setError(null);
          }}
          placeholder="Paste a token mint"
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          autoFocus={autoFocus}
          aria-invalid={error !== null}
          aria-describedby={error ? "mint-error" : "mint-help"}
        />
        <button className={styles.button} type="submit">
          Analyse
        </button>
      </div>
      {error ? (
        <p className={styles.error} id="mint-error" role="alert">
          {error}
        </p>
      ) : (
        <p className={styles.help} id="mint-help">
          The mint is the identity. Two tokens with the same symbol stay two separate pages.
        </p>
      )}
    </form>
  );
}
