import { api, type Order, type Position, type TicketBody } from "../api";
import type { Desk } from "../approval/Desk";

const closes = (p: Position, o: Order) => o.account === p.account && o.symbol === p.symbol && (o.status === "working" || o.status === "pending") && o.side === (p.qty > 0 ? "sell" : "buy_to_cover");
/** The resting stop that protects a position, if there is one. */
export const stopFor = (p: Position | undefined, orders: Order[]) => (p ? orders.find((o) => closes(p, o) && o.status === "working" && o.stop != null && !o.legs.length) : undefined);

/** Break-even is worth offering when the position is in profit and its stop still risks a loss. */
export function canBreakEven(p: Position | undefined, last: number | undefined, orders: Order[]): Order | undefined {
  const stop = stopFor(p, orders);
  if (!p?.avg || !last || !stop?.stop || stop.type === "trailing_stop") return undefined;
  const long = p.qty > 0;
  return (long ? last > p.avg && stop.stop < p.avg : last < p.avg && stop.stop > p.avg) ? stop : undefined;
}
export const breakEven = (desk: Desk, p: Position, stop: Order) => desk.propose(() => api.change(p.account, stop.id, +p.avg!.toFixed(2), null));

/** Close `qty` of a position at a target or a stop, whichever comes first. */
export const protect = (p: Position, qty: number, target: number, stop: number): TicketBody => ({
  account: p.account, symbol: p.symbol, side: p.qty > 0 ? "sell" : "buy_to_cover", qty, type: "oco", limit: target, stop, tif: "gtc",
});
