export const px = (v?: number | null) => (v == null ? "—" : Math.abs(v) >= 1 ? v.toFixed(2) : v.toFixed(4).replace(/0{1,2}$/, ""));
export const usd = (v?: number | null, digits = 2) =>
  v == null ? "—" : (v < 0 ? "-" : "") + "$" + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
export const pct = (v?: number | null, digits = 2) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(digits)}%`);
export const qty = (n: number) => (Math.abs(n) >= 1e4 ? `${(n / 1e3).toFixed(0)}K` : n.toLocaleString("en-US"));
export const sideWord = (s: string) => s.replaceAll("_", " ");
export const num = (s: string): number | null => {
  const v = parseFloat(s.replace(/[$,]/g, ""));
  return Number.isFinite(v) && v > 0 ? v : null;
};
export const clock = (t?: number | string | null) =>
  t == null ? "" : new Date(typeof t === "number" ? t * 1000 : t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

/** Signed dollars, with cents only when they matter: +$120, -$0.85. */
export const pnl = (v?: number | null) => (v == null ? "—" : `${v > 0 ? "+" : ""}${usd(v, Math.abs(v) < 10 && v !== 0 ? 2 : 0)}`);
export const tone = (v?: number | null) => (!v ? "" : v < 0 ? "neg" : "pos");
/** A formula's answer, short enough for a column. */
export const short = (v?: number | null) =>
  v == null ? "—" : Math.abs(v) >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : Math.abs(v) >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : Math.abs(v) >= 1e4 ? `${(v / 1e3).toFixed(0)}K` : Math.abs(v) >= 1000 ? v.toFixed(0) : v.toFixed(Math.abs(v) < 10 ? 2 : 1);
export const SYMBOL = /^[A-Z][A-Z0-9./]{0,9}$/;
