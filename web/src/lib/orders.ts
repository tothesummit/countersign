import type { Quote, Side, Tif, TicketBody } from "../api";
import { num, px } from "./format";

/** What the ladder needs to turn a click into a ticket. Shared with the ticket form. */
export interface Setup { account: string; qty: string; tif: Tif; stop: string; target: string; ext: boolean }

/** "2%" or "1.50" from a price, in the direction that protects the position. */
export function offset(spec: string, from: number): number | null {
  const s = spec.trim();
  if (!s) return null;
  const v = num(s.replace("%", ""));
  if (v == null) return null;
  return s.endsWith("%") ? (from * v) / 100 : v;
}

export const buys = (s: Side) => s === "buy" || s === "buy_to_cover";

/** Split an order's size across its targets, the remainder to the last (longest-running) part. */
export function exits(qty: number, stop: number | null, targets: number[]): Pick<TicketBody, "bracket_stop" | "bracket_target" | "scale"> {
  const each = Math.floor(qty / Math.max(1, targets.length));
  return {
    bracket_stop: stop, bracket_target: targets[targets.length - 1] ?? null,
    scale: targets.slice(0, -1).map((target) => ({ qty: each, stop, target })),
  };
}

/** "110, 115, 120": up to three targets. */
export const parts = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean).slice(0, 3);

/** A ladder click as a ticket: below the market on the buy side is a limit, above it a stop. */
export function orderAt(side: "buy" | "sell", price: number | null, symbol: string, q: Quote | undefined, held: number, s: Setup): TicketBody {
  const n = Math.floor(num(s.qty) ?? 0);
  const real: Side = side === "buy" ? (held < 0 ? "buy_to_cover" : "buy") : held > 0 ? "sell" : "sell_short";
  const t: TicketBody = { account: s.account, symbol, side: real, qty: n, type: "market", tif: s.tif, session: s.ext ? "extended" : "regular" };
  if (t.tif === "close") { t.session = "regular"; if (price != null) { t.type = "limit"; t.limit = price; } return t; }
  if (price != null) {
    const through = side === "buy" ? price > (q?.ask ?? q?.last ?? price) : price < (q?.bid ?? q?.last ?? price);
    if (through) { t.type = "stop"; t.stop = price; } else { t.type = "limit"; t.limit = price; }
  }
  if (s.ext && t.type !== "limit") { t.type = "limit"; t.limit = price ?? (side === "buy" ? q?.ask : q?.bid) ?? null; t.stop = null; }
  const ref = price ?? (side === "buy" ? q?.ask : q?.bid) ?? q?.last;
  if ((real === "buy" || real === "sell_short") && ref && !s.ext) {
    const sign = real === "buy" ? 1 : -1;
    const st = offset(s.stop, ref);
    const tg = parts(s.target).map((x) => offset(x, ref)).filter((x): x is number => x != null).map((x) => +(ref + sign * x).toFixed(2));
    Object.assign(t, exits(n, st ? +(ref - sign * st).toFixed(2) : null, tg));
  }
  return t;
}

export function say(t: TicketBody): string {
  const at = t.type === "market" ? "at market" : t.type === "limit" ? `limit ${px(t.limit)}` : t.type === "stop" ? `stop ${px(t.stop)}` : t.type;
  if (t.type === "oco") return `${t.side.replace(/_/g, " ")} ${t.qty} ${t.symbol}, target ${px(t.limit)} or stop ${px(t.stop)}`;
  const tg = [...(t.scale ?? []).map((x) => px(x.target)), ...(t.bracket_target ? [px(t.bracket_target)] : [])];
  const br = [t.bracket_stop ? `stop ${px(t.bracket_stop)}` : "", tg.length ? `target${tg.length > 1 ? "s" : ""} ${tg.join(" / ")}` : "", t.tif === "close" ? "at the close" : ""].filter(Boolean).join(", ");
  return `${t.side.replace(/_/g, " ")} ${t.qty || "?"} ${t.symbol} ${at}${br ? `, ${br}` : ""}`;
}
