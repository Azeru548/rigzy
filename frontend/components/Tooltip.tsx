"use client";

import type { ReactNode } from "react";

import styles from "./Tooltip.module.css";

const ALIGN = {
  start: styles.alignStart,
  center: styles.alignCenter,
  end: styles.alignEnd,
} as const;

/** Hover/focus tooltip for short controls and status explanations. Touch users keep the visible label. */
export function Tooltip({
  label,
  children,
  align = "center",
}: {
  label: string;
  children: ReactNode;
  align?: keyof typeof ALIGN;
}) {
  return (
    <span
      className={`${styles.wrap} ${ALIGN[align]}`}
      tabIndex={0}
      aria-label={label}
      title={label}
      role="note"
    >
      {children}
      <span className={styles.bubble} aria-hidden="true">
        {label}
      </span>
    </span>
  );
}
