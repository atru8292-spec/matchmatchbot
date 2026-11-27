import type { Config } from "tailwindcss";

// Цвета/радиусы/тени — через CSS-переменные (см. src/styles/index.css), OKLCH,
// тёмная тема переключается классом .dark на <html>. Значения — из brand_assets/brand-guide.md.
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        paper: "oklch(var(--color-paper) / <alpha-value>)",
        surface: "oklch(var(--color-surface) / <alpha-value>)",
        elevated: "oklch(var(--color-elevated) / <alpha-value>)",
        ink: "oklch(var(--color-ink) / <alpha-value>)",
        muted: "oklch(var(--color-muted) / <alpha-value>)",
        line: "oklch(var(--color-line) / <alpha-value>)",
        primary: "oklch(var(--color-primary) / <alpha-value>)",
        "primary-hover": "oklch(var(--color-primary-hover) / <alpha-value>)",
        "on-primary": "oklch(var(--color-on-primary) / <alpha-value>)",
        accent: "oklch(var(--color-accent) / <alpha-value>)",
        success: "oklch(var(--color-success) / <alpha-value>)",
        danger: "oklch(var(--color-danger) / <alpha-value>)",
        "success-bg": "oklch(var(--color-success-bg) / <alpha-value>)",
        "danger-bg": "oklch(var(--color-danger-bg) / <alpha-value>)",
        info: "oklch(var(--color-info) / <alpha-value>)",
        "info-bg": "oklch(var(--color-info-bg) / <alpha-value>)",
        neutral: "oklch(var(--color-neutral) / <alpha-value>)",
        "neutral-bg": "oklch(var(--color-neutral-bg) / <alpha-value>)",
        "accent-ink": "oklch(var(--color-accent-ink) / <alpha-value>)",
        "accent-bg": "oklch(var(--color-accent-bg) / <alpha-value>)",
        desk: "oklch(var(--color-desk) / <alpha-value>)",
        rail: "oklch(var(--color-rail) / <alpha-value>)",
        "rail-hover": "oklch(var(--color-rail-hover) / <alpha-value>)",
        "on-rail": "oklch(var(--color-on-rail) / <alpha-value>)",
        "tint-blush": "oklch(var(--tint-blush) / <alpha-value>)",
        "tint-butter": "oklch(var(--tint-butter) / <alpha-value>)",
        "tint-sky": "oklch(var(--tint-sky) / <alpha-value>)",
        "tint-mint": "oklch(var(--tint-mint) / <alpha-value>)",
        "tint-lilac": "oklch(var(--tint-lilac) / <alpha-value>)",
        "tint-stone": "oklch(var(--tint-stone) / <alpha-value>)",
      },
      fontFamily: {
        display: ['"Golos Text"', "system-ui", "sans-serif"],
        body: ["Manrope", "system-ui", "sans-serif"],
      },
      borderRadius: {
        control: "0.75rem", // 12px — кнопки/инпуты
        card: "1.25rem", // 20px — карточки (редизайн 2026-11-27: крупные скругления, как в референсах)
        panel: "1.75rem", // 28px — главная панель и меню на компьютере
      },
      boxShadow: {
        // слоёные тонированные тени (не flat shadow-md)
        soft: "0 1px 2px oklch(0.3 0.02 200 / 0.05), 0 4px 12px oklch(0.3 0.02 200 / 0.06)",
        lift: "0 2px 6px oklch(0.3 0.02 200 / 0.08), 0 12px 32px oklch(0.3 0.02 200 / 0.10)",
      },
      transitionTimingFunction: {
        standard: "cubic-bezier(0.2, 0, 0, 1)",
      },
    },
  },
  plugins: [],
} satisfies Config;
