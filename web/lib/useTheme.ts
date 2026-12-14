"use client";
import { useEffect, useState } from "react";

/** Day / Dusk. The saved choice (or the system setting) is applied before first paint by the script in app/layout.tsx;
 *  this reads it and flips it. */
export function useTheme() {
  const [theme, setTheme] = useState<"light" | "dark">("light");
  useEffect(() => { setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light"); }, []);
  const flip = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("mich-theme", next); } catch { /* private mode */ }
    setTheme(next);
  };
  return [theme, flip] as const;
}
