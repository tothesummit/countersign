import { useEffect, useState } from "react";

export const stored = <T,>(key: string, fallback: T): T => {
  try { return JSON.parse(localStorage.getItem(key) || "null") ?? fallback; } catch { return fallback; }
};

/** State that outlives a reload, kept in this browser. */
export function useStored<T>(key: string, fallback: T) {
  const [v, set] = useState<T>(() => stored(key, fallback));
  useEffect(() => { localStorage.setItem(key, JSON.stringify(v)); }, [key, v]);
  return [v, set] as const;
}
