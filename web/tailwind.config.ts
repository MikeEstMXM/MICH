import type { Config } from "tailwindcss";

// Colours, fonts and radii come from the MikeEstMXM design system tokens (CSS variables in ds/tokens), so Day and Dusk
// switch without Tailwind knowing about themes. Preflight is off: app/sim.css carries the resets from the design mock.
export default {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  corePlugins: { preflight: false },
  theme: {
    extend: {
      colors: {
        surface: "var(--surface)", raised: "var(--surface-raised)", ink: "var(--ink)", muted: "var(--ink-muted)",
        line: "var(--border)", accent: "var(--accent)", positive: "var(--positive)", negative: "var(--negative)",
        caution: "var(--caution)", data1: "var(--data-1)", data2: "var(--data-2)",
      },
      fontFamily: { display: "var(--font-display)", sans: "var(--font-sans)", mono: "var(--font-mono)" },
      borderRadius: { sm: "var(--radius-sm)", md: "var(--radius-md)", lg: "var(--radius-lg)" },
    },
  },
} satisfies Config;
