"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { isValidMint } from "@/lib/format";

import styles from "./SearchForm.module.css";

export function SearchForm({
  autoFocus = false,
  variant = "hero",
  id = "mint",
}: {
  autoFocus?: boolean;
  variant?: "hero" | "compact";
  id?: string;
}) {
  const router = useRouter();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();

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
    startTransition(() => {
      router.push(`/token/${mint}`);
    });
  }

  const errorId = `${id}-error`;
  const helpId = `${id}-help`;

  return (
    <form className={`${styles.form} ${variant === "compact" ? styles.compact : styles.hero}`} onSubmit={submit} noValidate>
      <label className={styles.label} htmlFor={id}>
        Solana mint address
      </label>
      <div className={styles.row}>
        <input
          id={id}
          name="mint"
          className={`mono ${styles.input}`}
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
            if (error) setError(null);
          }}
          placeholder={variant === "hero" ? "Paste a Solana token address..." : "Paste a token mint"}
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          autoFocus={autoFocus}
          aria-invalid={error !== null}
          aria-describedby={error ? errorId : helpId}
        />
        <button
          className={styles.button}
          type="submit"
          title="Analyse this mint"
          aria-label={pending ? "Analysing token" : "Analyse this mint"}
          aria-busy={pending}
          disabled={pending}
        >
          <span>{pending ? "Analysing…" : "Analyse a token"}</span>
          <svg className={styles.arrow} width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
            <path d="M2 8h11M9 3.5 13.5 8 9 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      </div>
      {error ? (
        <p className={styles.error} id={errorId} role="alert">
          {error}
        </p>
      ) : (
        <p className={styles.help} id={helpId}>
          The mint is the identity. Two tokens with the same symbol stay two separate pages.
        </p>
      )}
    </form>
  );
}
