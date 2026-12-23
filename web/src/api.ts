// The local API. Every mutating request carries X-Countersign, which the server requires.

export type Side = "buy" | "sell" | "sell_short" | "buy_to_cover";
export type OrderType = "market" | "limit" | "stop" | "stop_limit" | "trailing_stop" | "oco";
export type Tif = "day" | "gtc" | "close";
export type Action = "buy_to_open" | "sell_to_open" | "buy_to_close" | "sell_to_close";

export interface Quote {
  symbol: string; last?: number; bid?: number; ask?: number; bid_size?: number; ask_size?: number;
  open?: number; high?: number; low?: number; prev_close?: number; volume?: number; change_pct?: number; at?: number;
}
export interface Bar { time: number | string; open: number; high: number; low: number; close: number; volume: number }
export interface Account {
  id: string; label: string; value: number; cash: number; buying_power: number; day_pnl?: number | null;
  paper: boolean; execution: boolean; rules: Record<string, unknown>;
}
export interface Position { account: string; symbol: string; qty: number; avg?: number | null; value: number; day_pnl?: number | null;
  asset: "stock" | "option"; underlying?: string | null; price?: number | null }
export interface Leg { symbol: string; action: Action; ratio: number }
export interface Order {
  id: string; account: string; symbol: string; side: Side; qty: number; filled: number; type: OrderType;
  limit?: number | null; stop?: number | null; trail?: number | null; tif: string;
  status: "working" | "pending" | "filled" | "canceled" | "rejected" | "expired" | "replaced";
  fill_price?: number | null; parent?: string | null; group?: string | null; legs: (Leg & { fill_price?: number | null })[]; desc?: string | null; cancelable: boolean; entered?: number | null; why?: string | null;
}
export interface Depth { symbol: string; bids: [number, number][]; asks: [number, number][] }
export interface Check { name: string; ok: boolean; detail: string }
export interface Preview {
  ticket: string; kind: "new" | "replace" | "flatten"; token: string | null; expires_s: number; summary: string;
  intent: Record<string, unknown> & { text: string; account: string; symbol: string };
  gate: { passed: boolean; checks: Check[]; cautions: string[] };
  broker: { local_only: boolean; rejects: string[]; warnings: string[]; notes: string[]; commission?: number | null };
  price: number | null; value: number | null; cash_after: number | null; loss_at_stop: number | null;
  stop_distance: number | null; pct_of_account: number | null; execution: boolean; broker_name: string;
  option?: { max_loss: number | null; max_gain: number | null; breakevens: number[]; chance?: number | null } | null;
}
export interface Status {
  version: string; demo: boolean; broker: { id: string; name: string };
  auth: { ok: boolean; detail: string; expires_at?: number | null; warn: boolean };
  capabilities: { order_types: OrderType[]; brackets: boolean; depth: boolean; broker_preview: boolean; options: boolean; scaled_exits: boolean; news: boolean };
  accounts: Account[]; halt: boolean; halt_reason: string; keys: Record<string, boolean>;
  model: { provider: string; model: string }; token_s: number; rules_file: string; journal_file: string;
}
export interface TicketBody {
  text?: string; account: string; symbol: string; side: Side; qty: number; type: OrderType;
  limit?: number | null; stop?: number | null; trail?: number | null; trail_unit?: "percent" | "value";
  tif: Tif; session?: "regular" | "extended"; bracket_stop?: number | null; bracket_target?: number | null;
  scale?: { qty: number; stop?: number | null; target?: number | null }[];
}
export interface OptionBody { text?: string; account: string; symbol: string; legs: Leg[]; qty: number; type: "limit" | "market"; limit: number | null; tif: "day" | "gtc" }
export interface OptionQuote {
  symbol: string; bid?: number | null; ask?: number | null; last?: number | null; mark?: number | null; volume?: number | null; open_interest?: number | null;
  iv?: number | null; delta?: number | null; gamma?: number | null; theta?: number | null; vega?: number | null;
}
export interface Chain { symbol: string; expiry: string; spot: number | null; days: number; rows: [number, OptionQuote | null, OptionQuote | null][] }
export interface Analysis {
  points: [number, number, number][]; spot: number; now: number; breakevens: number[]; max_loss: number | null; max_gain: number | null; unlimited_loss: boolean;
  mixed: boolean; chance: number | null; days: number; iv: number; one_sd: [number, number]; greeks: Record<"delta" | "gamma" | "theta" | "vega", number>;
  kind: string; quotes: Record<string, OptionQuote>; no_iv: string[];
}
export interface Study { name: string; formula: string; pane: "price" | "own"; style: string[]; levels: number[] }
export interface Named { name: string; formula: string }
export interface Library { builtin: { studies: Study[]; columns: Named[] }; mine: { studies: Study[]; columns: Named[] }; functions: string[]; series: string[] }
export interface Profile { step: number; rows: [number, number][]; peak: number | null; low: number | null; high: number | null }
export interface ChartData { bars: Bar[]; studies: { plots: (number | null)[][]; error?: string }[]; profile: Profile | null }
export interface BookRow extends Position {
  underlying: string; spot: number | null; iv: number | null; beta: number | null; open_pnl: number | null; open_pct: number | null;
  delta: number | null; gamma: number | null; theta: number | null; vega: number | null; index_delta: number | null;
}
export interface Book { index: string; index_price: number | null; rows: BookRow[]; missing: string[]; total: Record<"value" | "day_pnl" | "open_pnl" | "theta" | "vega" | "index_delta", number> }
export interface Stats { trades: number; pnl: number; win_rate: number | null; avg_win: number | null; avg_loss: number | null; profit_factor: number | null; expectancy: number | null; max_drawdown: number }
export interface Trip {
  symbol: string; underlying: string; side: string; qty: number; entry: number; exit: number; opened: string; closed: string; ticket: string | null; pnl: number;
  pct: number | null; minutes: number; notes: { at: string; text: string; tags: string[] }[];
}
export interface Review { stats: Stats; orphans: number; trips: Trip[]; by: Record<"symbol" | "side" | "hour" | "held" | "tag", (Stats & { name: string })[]> }
export interface Listing { symbol: string; name: string }
export interface Headline { at?: number | null; text: string; source: string; url?: string | null }
export interface ScanBody { min_price: number | null; max_price: number | null; min_change: number | null; max_change: number | null; min_volume: number | null; sort: "up" | "down" | "volume" }
export interface ScanResult { scanned: number; matched: number; at: number; note: string; rows: { symbol: string; name: string; last: number; change_pct: number; volume: number | null }[] }
export interface Report { symbol: string; name: string; date: string; when: string; estimate: number | null }
export interface EarningsCalendar { needs_key: boolean; at: number | null; note: string; error: string; rows: Report[] }
export interface Notice { kind: string; title?: string; text?: string; result?: string; at?: number | string }

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: method === "GET" ? {} : { "content-type": "application/json", "x-countersign": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await r.text();
  const data = text ? JSON.parse(text) : null;
  if (!r.ok) {
    const d = data?.detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x: { msg: string }) => x.msg).join("; ") : r.statusText;
    throw Object.assign(new Error(msg), { status: r.status });
  }
  return data as T;
}

export const api = {
  status: () => call<Status>("GET", "/api/status"),
  positions: () => call<Position[]>("GET", "/api/positions"),
  orders: () => call<Order[]>("GET", "/api/orders"),
  quotes: (symbols: string[]) => call<Record<string, Quote>>("GET", `/api/quotes?symbols=${encodeURIComponent(symbols.join(","))}`),
  bars: (symbol: string, tf: string) => call<Bar[]>("GET", `/api/bars/${encodeURIComponent(symbol)}?tf=${tf}`),
  chart: (b: { symbol: string; tf: string; ext: boolean; studies: string[]; profile: boolean }) => call<ChartData>("POST", "/api/chart", b),
  profile: (symbol: string) => call<Profile>("GET", `/api/profile/${encodeURIComponent(symbol)}`),
  evaluate: (symbols: string[], tf: string, formulas: string[]) =>
    call<{ rows: Record<string, (number | null)[]>; errors: Record<string, string> }>("POST", "/api/evaluate", { symbols, tf, formulas }),
  search: (q: string) => call<Listing[]>("GET", `/api/search?q=${encodeURIComponent(q.slice(0, 40))}`),
  scan: (f: ScanBody) => call<ScanResult>("POST", "/api/scan", f),
  earnings: () => call<EarningsCalendar>("GET", "/api/earnings"),
  news: (symbol: string) => call<Headline[]>("GET", `/api/news/${encodeURIComponent(symbol)}`),
  library: () => call<Library>("GET", "/api/library"),
  saveLibrary: (mine: Library["mine"]) => call("PUT", "/api/library", mine),
  expirations: (symbol: string) => call<string[]>("GET", `/api/options/${encodeURIComponent(symbol)}/expirations`),
  chain: (symbol: string, expiry: string) => call<Chain>("GET", `/api/options/${encodeURIComponent(symbol)}/chain?expiry=${expiry}`),
  analyze: (b: { symbol: string; legs: Leg[]; qty: number; price: number; days?: number; iv_shift?: number; shares?: number; share_cost?: number }) =>
    call<Analysis>("POST", "/api/options/analyze", b),
  previewOption: (t: OptionBody) => call<Preview>("POST", "/api/option/preview", t),
  book: (account: string, index: string) => call<Book>("GET", `/api/portfolio?account=${encodeURIComponent(account)}&index=${encodeURIComponent(index)}`),
  review: (account: string) => call<Review>("GET", `/api/review?account=${encodeURIComponent(account)}`),
  note: (ticket: string, text: string, tags: string[]) => call("POST", "/api/review/note", { ticket, text, tags }),
  notices: () => call<(Notice & { event: string; at: string } & Record<string, any>)[]>("GET", "/api/notices"),
  depth: (symbol: string) => call<Depth | null>("GET", `/api/depth/${encodeURIComponent(symbol)}`),
  preview: (t: TicketBody) => call<Preview>("POST", "/api/order/preview", t),
  change: (account: string, order_id: string, price: number | null, qty: number | null) =>
    call<Preview>("POST", "/api/order/change", { account, order_id, price, qty }),
  flatten: (account: string, symbol: string) => call<Preview>("POST", "/api/order/flatten", { account, symbol }),
  send: (token: string) => call<{ ticket: string; order_id: string | null; status: string; summary: string; detail: string }>("POST", "/api/order/send", { token }),
  cancel: (account: string, order_id: string) => call<{ ok: boolean }>("POST", "/api/order/cancel", { account, order_id }),
  cancelAll: (account: string, symbol?: string) => call<{ cancelled: number }>("POST", "/api/order/cancel-all", { account, symbol }),
  execution: (account: string, on: boolean, confirm = "") => call("POST", "/api/execution", { account, on, confirm }),
  halt: (on: boolean, confirm = "") => call("POST", "/api/halt", { on, confirm }),
  journal: (n = 300) => call<Record<string, unknown>[]>("GET", `/api/journal?n=${n}`),
  watchlists: () => call<{ lists: { name: string; symbols: string[] }[] }>("GET", "/api/watchlists"),
  saveWatchlists: (lists: { name: string; symbols: string[] }[]) => call("PUT", "/api/watchlists", { lists }),
  alerts: () => call<AlertRow[]>("GET", "/api/alerts"),
  addAlert: (a: { symbol: string; kind: AlertKind; op: string; value?: number | null; note?: string; tf?: string; formula?: string; line?: [number | string, number][] }) => call<AlertRow>("POST", "/api/alerts", a),
  delAlert: (id: string) => call("DELETE", `/api/alerts/${id}`),
  rearm: (id: string, value?: number) => call("POST", `/api/alerts/${id}/rearm`, { value }),
  compile: (text: string) => call<Compiled>("POST", "/api/compile", { text }),
  agents: () => call<AgentRow[]>("GET", "/api/agents"),
  saveAgent: (spec: Record<string, unknown>) => call<AgentRow>("POST", "/api/agents", spec),
  agentState: (id: string, state: string) => call("POST", `/api/agents/${id}/state`, { state }),
  delAgent: (id: string) => call("DELETE", `/api/agents/${id}`),
  putKey: (name: string, value: string) => call("POST", "/api/keys", { name, value }),
  delKey: (name: string) => call("DELETE", `/api/keys/${name}`),
  setModel: (m: { provider?: string; model?: string; base_url?: string }) => call("PUT", "/api/settings/model", m),
  schwabLogin: () => call<{ url: string; callback: string }>("GET", "/api/schwab/login"),
  schwabFinish: (url: string) => call("POST", "/api/schwab/login", { url }),
};

export type AlertKind = "price" | "vwap" | "move" | "line" | "formula";
export interface AlertRow {
  id: string; symbol: string; kind: AlertKind; op: string; value?: number | null; note: string; tf: string; formula: string; error?: string;
  fired_at?: number | null; fired_price?: number; fired_ref?: number; last_relation?: string | null;
}
export interface Compiled {
  kind: "agent" | "order"; spec: Record<string, any> | null; order: Record<string, any> | null; errors: string[];
  assumptions: string[]; questions: string[]; description: string | null; model: string;
}
export interface AgentRow {
  spec: Record<string, any> & { id: string; name: string; prompt: string; state: "paused" | "preview" };
  runtime: { fires: Record<string, any>[]; log: Record<string, any>[]; last_check?: Record<string, any>; error?: string };
  description: string | null; errors: string[];
}
