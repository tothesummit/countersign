import { useState } from "react";
import { api, type Status } from "../api";

function KeyRow({ name, label, set, onDone }: { name: string; label: string; set: boolean; onDone: () => void }) {
  const [v, setV] = useState("");
  const [err, setErr] = useState("");
  return (
    <div className="keyrow">
      <span className="grow">{label}</span>
      <span className={set ? "pos small" : "muted small"}>{set ? "set" : "not set"}</span>
      <input type="password" autoComplete="off" value={v} onChange={(e) => setV(e.target.value)} placeholder={set ? "replace" : "paste"} aria-label={label} />
      <button type="button" className="btn" disabled={!v.trim()} onClick={async () => { try { await api.putKey(name, v); setV(""); setErr(""); onDone(); } catch (e) { setErr((e as Error).message); } }}>Save</button>
      {set ? <button type="button" className="link small" onClick={async () => { await api.delKey(name); onDone(); }}>remove</button> : null}
      {err ? <div className="bad small">{err}</div> : null}
    </div>
  );
}

/** Onboarding: broker and model keys go straight to the OS keychain and are never shown again. */
export default function Keys({ status, onDone }: { status: Status; onDone: () => void }) {
  const k = status.keys;
  const [provider, setProvider] = useState(status.model.provider);
  const [model, setModel] = useState("");
  const [base, setBase] = useState("");
  const [login, setLogin] = useState<{ url: string; callback: string } | null>(null);
  const [received, setReceived] = useState("");
  const [msg, setMsg] = useState("");
  return (
    <div className="keys">
      <p className="small muted">Keys are saved to your OS keychain by this process. They are never written to a file, the journal or a log, and this page can't read them back.</p>
      <div className="label">Alpaca</div>
      <ol className="small steps"><li>Sign up at alpaca.markets and open the paper account.</li><li>Generate an API key and paste both halves here.</li><li>Restart with <code>countersign up --broker alpaca</code>.</li></ol>
      <KeyRow name="alpaca.key_id" label="Key ID" set={k["alpaca.key_id"]} onDone={onDone} />
      <KeyRow name="alpaca.secret" label="Secret" set={k["alpaca.secret"]} onDone={onDone} />

      <div className="label">Schwab</div>
      <ol className="small steps">
        <li>Register your own app at developer.schwab.com (Trader API, Individual). Callback URL: <code>https://127.0.0.1:8182</code>. Approval takes a few days.</li>
        <li>Paste the app key and secret here.</li>
        <li>Log in below. The login lasts 7 days; the header warns a day before it ends.</li>
        <li>Restart with <code>countersign up --broker schwab</code>.</li>
      </ol>
      <KeyRow name="schwab.app_key" label="App key" set={k["schwab.app_key"]} onDone={onDone} />
      <KeyRow name="schwab.app_secret" label="App secret" set={k["schwab.app_secret"]} onDone={onDone} />
      <div className="row gap">
        <button type="button" className="btn" disabled={!k["schwab.app_key"]} onClick={async () => { try { setLogin(await api.schwabLogin()); setMsg(""); } catch (e) { setMsg((e as Error).message); } }}>Log in to Schwab</button>
        <span className={k["schwab.token"] ? "pos small" : "muted small"}>{k["schwab.token"] ? "logged in" : "not logged in"}</span>
      </div>
      {login ? (
        <div className="card">
          <p className="small">1. <a href={login.url} target="_blank" rel="noreferrer">Open Schwab's login</a> and approve your accounts.</p>
          <p className="small">2. Schwab sends your browser to <code>{login.callback}/…</code>, which won't load. That's expected. Copy that whole address and paste it here:</p>
          <input value={received} onChange={(e) => setReceived(e.target.value)} placeholder="https://127.0.0.1:8182/?code=…" aria-label="Address Schwab sent you to" />
          <button type="button" className="btn primary" disabled={!received.startsWith("https://127.0.0.1")} onClick={async () => {
            try { await api.schwabFinish(received); setLogin(null); setReceived(""); setMsg("Logged in. Restart with --broker schwab if you aren't on it."); onDone(); } catch (e) { setMsg((e as Error).message); }
          }}>Finish login</button>
        </div>
      ) : null}
      {msg ? <div className="small">{msg}</div> : null}

      <div className="label">Earnings dates (optional)</div>
      <p className="small muted">Get a free key at alphavantage.co/support.</p>
      <KeyRow name="data.alphavantage" label="Alpha Vantage key" set={k["data.alphavantage"]} onDone={onDone} />

      <div className="label">Model (for compiling English)</div>
      <div className="grid2">
        <label>Provider<select value={provider} onChange={(e) => setProvider(e.target.value)}>
          <option value="anthropic">Anthropic</option><option value="openai">OpenAI</option><option value="local">Local (OpenAI-compatible, e.g. Ollama)</option><option value="stub">Built-in stub (no model)</option>
        </select></label>
        <label>Model<input value={model} placeholder={status.model.model} onChange={(e) => setModel(e.target.value)} /></label>
        {provider === "local" || provider === "openai" ? <label className="span2">Base URL<input value={base} placeholder={provider === "local" ? "http://127.0.0.1:11434/v1" : "https://api.openai.com/v1"} onChange={(e) => setBase(e.target.value)} /></label> : null}
      </div>
      <button type="button" className="btn" onClick={async () => { await api.setModel({ provider, model: model || undefined, base_url: base || undefined }); onDone(); }}>Use this model</button>
      <KeyRow name="model.anthropic" label="Anthropic API key" set={k["model.anthropic"]} onDone={onDone} />
      <KeyRow name="model.openai" label="OpenAI API key" set={k["model.openai"]} onDone={onDone} />
      <p className="small muted">The model only proposes. It sees the words you type and your account names, never your balances, and it has no way to reach the broker.</p>
      <p className="small muted">Rules: <code>{status.rules_file}</code><br />Journal: <code>{status.journal_file}</code></p>
    </div>
  );
}
