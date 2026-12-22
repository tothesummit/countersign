import { api, type Action, type Chain, type Leg, type OptionQuote, type Position } from "../api";

export interface Contract { root: string; expiry: string; right: "C" | "P"; strike: number }
export function parse(symbol: string): Contract {
  const m = /^([A-Z]{1,5}\d?)(\d\d)(\d\d)(\d\d)([CP])(\d{8})$/.exec(symbol)!;
  return { root: m[1], expiry: `20${m[2]}-${m[3]}-${m[4]}`, right: m[5] as "C" | "P", strike: +m[6] / 1000 };
}
export const day = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: iso.slice(0, 4) === String(new Date().getFullYear()) ? undefined : "2-digit" });
export const daysTo = (iso: string) => Math.max(0, Math.round((Date.parse(`${iso}T21:00:00Z`) - Date.now()) / 86400e3));
export const nameOf = (symbol: string) => { const c = parse(symbol); return `${day(c.expiry)} ${c.strike} ${c.right === "C" ? "call" : "put"}`; };
export const sign = (l: Leg) => (l.action.startsWith("buy") ? 1 : -1);

/** Buying what you're short closes it; selling what you're long closes it. */
export function actionFor(symbol: string, buy: boolean, held: Position[]): Action {
  const n = held.find((p) => p.symbol === symbol)?.qty ?? 0;
  return buy ? (n < 0 ? "buy_to_close" : "buy_to_open") : n > 0 ? "sell_to_close" : "sell_to_open";
}

/** The net price in the middle, and the one that should fill now. Null without a quote on every leg. */
export function market(legs: Leg[], q: Record<string, OptionQuote>): { mid: number; now: number } | null {
  let mid = 0, now = 0;
  for (const l of legs) {
    const x = q[l.symbol];
    if (!x || x.bid == null || !x.ask) return null;
    mid += sign(l) * l.ratio * ((x.bid + x.ask) / 2);
    now += l.ratio * (sign(l) > 0 ? x.ask : -x.bid);
  }
  return { mid: +mid.toFixed(2), now: +now.toFixed(2) };
}

export const PRESETS = ["Buy call", "Buy put", "Call spread", "Put spread", "Covered call", "Cash-secured put", "Straddle", "Strangle", "Butterfly", "Iron condor", "Calendar"] as const;

/** A common shape centred on the current price. Strikes are a starting point to adjust, not advice. */
export async function preset(name: (typeof PRESETS)[number], ch: Chain, expiries: string[], held: Position[]): Promise<Leg[]> {
  const ks = ch.rows.map((r) => r[0]), spot = ch.spot ?? ks[Math.floor(ks.length / 2)];
  const near = (p: number) => ch.rows.reduce((b, r, i) => (Math.abs(r[0] - p) < Math.abs(ch.rows[b][0] - p) ? i : b), 0);
  const mid = near(spot), w = Math.max(1, near(spot * 1.02) - mid);
  const leg = (i: number, right: "C" | "P", buy: boolean, ratio = 1): Leg => {
    const q = ch.rows[Math.min(Math.max(i, 0), ch.rows.length - 1)][right === "C" ? 1 : 2];
    if (!q) throw new Error("That strike isn't listed for this expiry");
    return { symbol: q.symbol, action: actionFor(q.symbol, buy, held), ratio };
  };
  switch (name) {
    case "Buy call": return [leg(mid, "C", true)];
    case "Buy put": return [leg(mid, "P", true)];
    case "Call spread": return [leg(mid, "C", true), leg(mid + w, "C", false)];
    case "Put spread": return [leg(mid, "P", true), leg(mid - w, "P", false)];
    case "Covered call": return [leg(mid + w, "C", false)];
    case "Cash-secured put": return [leg(mid - w, "P", false)];
    case "Straddle": return [leg(mid, "C", true), leg(mid, "P", true)];
    case "Strangle": return [leg(mid + w, "C", true), leg(mid - w, "P", true)];
    case "Butterfly": return [leg(mid - w, "C", true), leg(mid, "C", false, 2), leg(mid + w, "C", true)];
    case "Iron condor": return [leg(mid - 2 * w, "P", true), leg(mid - w, "P", false), leg(mid + w, "C", false), leg(mid + 2 * w, "C", true)];
    case "Calendar": {
      const front = leg(mid, "C", false);
      return [front, { ...(await sameStrikeLater(front.symbol, ch.symbol, expiries)), action: "buy_to_open" }];
    }
  }
}

/** The same strike about a month further out. */
async function sameStrikeLater(symbol: string, underlying: string, expiries: string[]): Promise<Leg> {
  const c = parse(symbol), later = expiries.filter((e) => e > c.expiry);
  for (const e of [later.find((x) => daysTo(x) - daysTo(c.expiry) >= 21) ?? later[later.length - 1], ...later]) {
    if (!e) break;
    const q = (await api.chain(underlying, e)).rows.find((r) => r[0] === c.strike)?.[c.right === "C" ? 1 : 2];
    if (q) return { symbol: q.symbol, action: "buy_to_open", ratio: 1 };
  }
  throw new Error("No later expiry lists that strike");
}

export const close = (p: Position): Leg => ({ symbol: p.symbol, action: p.qty > 0 ? "sell_to_close" : "buy_to_close", ratio: 1 });
/** Close a contract and open the same strike later, as one order. */
export async function roll(p: Position): Promise<Leg[]> {
  const under = p.underlying!, next = await sameStrikeLater(p.symbol, under, await api.expirations(under));
  return [close(p), { ...next, action: p.qty > 0 ? "buy_to_open" : "sell_to_open" }];
}
