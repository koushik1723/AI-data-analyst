import type { Cell } from "./types";

const full = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const monthYear = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" });

// A monthly bucket: "2026-06", "2026-06-01" or "2026-06-01T00:00:00".
const FIRST_OF_MONTH = /^(\d{4})-(\d{2})(-01(T00:00:00)?)?$/;

export function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function formatNumber(value: number): string {
  return full.format(value);
}

/** Axis ticks: in full under 10,000, compact above (10K, 1.2M). */
export function formatTick(value: number): string {
  return Math.abs(value) < 10_000 ? full.format(value) : compact.format(value);
}

/** "2026-06" / "2026-06-01" -> "Jun 2026" (monthly buckets); other values unchanged. */
export function formatCategory(value: Cell): string {
  if (typeof value === "string") {
    const m = FIRST_OF_MONTH.exec(value);
    if (m) return monthYear.format(new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, 1)));
    return value;
  }
  if (isNumber(value)) return formatNumber(value);
  return value === null ? "" : String(value);
}

/** snake_case column -> "Snake case" for headers and legends. */
export function prettyColumn(name: string): string {
  const spaced = name.replace(/_/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}
