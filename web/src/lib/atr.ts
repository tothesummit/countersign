import type { Bar } from "../api";

/** Average true range, for the ticket's stop suggestion. */
export function atr(bars: Bar[], n = 14): number | null {
  if (bars.length < n + 1) return null;
  const tr = bars.slice(1).map((b, i) => Math.max(b.high - b.low, Math.abs(b.high - bars[i].close), Math.abs(b.low - bars[i].close)));
  return tr.slice(-n).reduce((a, b) => a + b, 0) / n;
}
