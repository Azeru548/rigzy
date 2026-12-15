/** Small display helpers. Metrics always use the API's `display` string, never a re-derivation. */

const BASE58 = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;

export function isValidMint(value: string): boolean {
  return BASE58.test(value.trim());
}

export function shortAddress(address: string, head = 6, tail = 6): string {
  if (address.length <= head + tail + 1) return address;
  return `${address.slice(0, head)}…${address.slice(-tail)}`;
}

export function formatAge(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "unknown";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

export function formatUtc(iso: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export function formatDateUtc(iso: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toISOString().slice(0, 10);
}

export function formatCount(value: number): string {
  return new Intl.NumberFormat("en-US").format(value);
}

export function describeLevel(level: string, windowStart: string | null, windowEnd: string | null): string {
  switch (level) {
    case "EXACT":
      return "Same launch day, DEX and quote asset.";
    case "DROP_DEX":
      return "Same launch day and quote asset; DEX widened.";
    case "DROP_QUOTE":
      return "Same launch day; DEX and quote asset widened.";
    case "WEEK":
      return windowStart && windowEnd
        ? `Launch week ${windowStart} to ${windowEnd}; DEX and quote widened.`
        : "Launch week; DEX and quote widened.";
    case "MONTH":
      return windowStart && windowEnd
        ? `Launch month ${windowStart} to ${windowEnd}; DEX and quote widened.`
        : "Launch month; DEX and quote widened.";
    default:
      return level;
  }
}

/** USD amount with a fixed number of fraction digits. Missing values stay unavailable, never zero. */
export function formatUsd(value: number | null | undefined, fractionDigits = 2): string {
  if (value === null || value === undefined) return "—";
  return `$${value.toLocaleString("en-US", { minimumFractionDigits: fractionDigits, maximumFractionDigits: fractionDigits })}`;
}

/** A share as a percent. Missing values stay unavailable, never zero. */
export function formatPercent(value: number | null | undefined, fractionDigits = 1): string {
  if (value === null || value === undefined) return "—";
  return `${(value * 100).toFixed(fractionDigits)}%`;
}

/** Position of a value inside a [min, max] range, clamped to 0..1. */
export function positionInRange(value: number | null, min: number | null, max: number | null): number | null {
  if (value === null || min === null || max === null) return null;
  if (max <= min) return 0.5;
  return Math.min(1, Math.max(0, (value - min) / (max - min)));
}
