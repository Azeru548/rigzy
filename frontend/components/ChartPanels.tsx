"use client";

import { useState } from "react";

import { SplitBar } from "./charts";
import styles from "./ChartPanels.module.css";

export interface FlowWindowOption {
  key: string;
  label: string;
  buyShare: number | null;
  buys: number | null;
  sells: number | null;
}

export function FlowWindowPicker({ windows }: { windows: FlowWindowOption[] }) {
  const [active, setActive] = useState(windows[0]?.key ?? "h24");
  const current = windows.find((w) => w.key === active) ?? windows[0];
  return (
    <div>
      <div role="tablist" aria-label="Flow window" className={styles.tabs}>
        {windows.map((w) => (
          <button
            key={w.key}
            type="button"
            role="tab"
            aria-selected={active === w.key}
            title={`Show the ${w.label} window`}
            onClick={() => setActive(w.key)}
            className={`${styles.tab} ${active === w.key ? styles.tabActive : ""}`}
          >
            {w.label}
          </button>
        ))}
      </div>
      {current ? (
        <SplitBar
          label={`${current.label} buys vs sells`}
          leftLabel="Buys"
          rightLabel="Sells"
          leftValue={current.buys}
          rightValue={current.sells}
          leftShare={current.buyShare}
        />
      ) : null}
    </div>
  );
}
