import { useState } from "react";
import type { Library } from "../api";

/** A formula box with the language's names one click away. */
export default function Formula({ value, onChange, lib, rows = 3, placeholder = "close > sma(close, 50) and volume > sma(volume, 20)" }: {
  value: string; onChange: (v: string) => void; lib: Library | null; rows?: number; placeholder?: string;
}) {
  const [help, setHelp] = useState(false);
  return (
    <div className="formula">
      <textarea aria-label="Formula" className="mono" rows={rows} spellCheck={false} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      <button type="button" className="link small" onClick={() => setHelp(!help)}>{help ? "Hide" : "What can I write?"}</button>
      {help && lib ? (
        <div className="small muted help">
          <p>Compare prices and studies: <code>crosses_above(close, vwap())</code>. One bar back: <code>close[1]</code>. Name a step on its own line: <code>fast = ema(close, 9)</code>. The last line is the answer.</p>
          <p>{lib.series.map((s) => <code key={s}>{s}</code>)}</p>
          <p>{lib.functions.map((s) => <button key={s} type="button" className="link mono" onClick={() => onChange(`${value}${value && !/[\s(]$/.test(value) ? " " : ""}${s}(`)}>{s}</button>)}</p>
        </div>
      ) : null}
    </div>
  );
}
