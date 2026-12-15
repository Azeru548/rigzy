"use client";

import type { ReactNode } from "react";

import styles from "./Tooltip.module.css";

/** Hover/focus tooltip for icon-only and short controls. Touch users keep the visible label. */
export function Tooltip({ label, children }: { label: string; children: ReactNode }) {
  return (
    <span className={styles.wrap} tabIndex={0} aria-label={label} title={label} role="note">
      {children}
      <span className={styles.bubble} aria-hidden="true">
        {label}
      </span>
    </span>
  );
}
