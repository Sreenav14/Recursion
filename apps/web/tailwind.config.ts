import type { Config } from "tailwindcss";

// Semantic tokens only (handoff §4): every color resolves to a CSS custom
// property defined in src/index.css for [data-theme="dark"] and
// [data-theme="light"], using the exact values from the prototype.
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "var(--bg)",
        rail: "var(--rail)",
        panel: "var(--panel)",
        raised: "var(--lift)",
        hover: "var(--hover)",
        line: "var(--border)",
        control: "var(--control)",
        ink: "var(--ink)",
        muted: "var(--muted)",
        subtle: "var(--sub)",
        brand: "var(--accent)",
        onbrand: "var(--on)",
        positive: "var(--good)",
        warning: "var(--warn)",
        failure: "var(--bad)",
        info: "var(--blue)",
        select: "var(--select)",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "-apple-system", "BlinkMacSystemFont", "'Segoe UI'", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Consolas", "monospace"],
      },
      boxShadow: {
        overlay: "var(--shadow)",
      },
    },
  },
  plugins: [],
} satisfies Config;
