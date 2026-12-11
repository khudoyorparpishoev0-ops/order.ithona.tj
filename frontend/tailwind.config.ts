import type { Config } from "tailwindcss";

// Все значения — ссылки на CSS-переменные из src/styles/tokens.css (docs/DESIGN_SYSTEM.md).
// Литералы цветов и размеров в компонентах запрещены.
const v = (name: string) => `var(--${name})`;

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  darkMode: ["selector", '[data-theme="dark"]'],
  theme: {
    screens: { sm: "390px", md: "768px", lg: "1024px", xl: "1280px", "2xl": "1440px" },
    colors: {
      transparent: "transparent",
      current: "currentColor",
      bg: v("color-bg"),
      surface: { DEFAULT: v("color-surface"), raised: v("color-surface-raised"), sunken: v("color-surface-sunken") },
      border: { DEFAULT: v("color-border"), strong: v("color-border-strong") },
      text: { DEFAULT: v("color-text"), secondary: v("color-text-secondary"), disabled: v("color-text-disabled"), "on-accent": v("color-text-on-accent") },
      accent: { DEFAULT: v("color-accent"), hover: v("color-accent-hover"), subtle: v("color-accent-subtle") },
      focus: v("color-focus"),
      overlay: v("color-overlay"),
      success: { DEFAULT: v("color-success"), bg: v("color-success-bg") },
      warning: { DEFAULT: v("color-warning"), bg: v("color-warning-bg") },
      danger: { DEFAULT: v("color-danger"), bg: v("color-danger-bg") },
      info: { DEFAULT: v("color-info"), bg: v("color-info-bg") },
      finance: {
        positive: v("color-finance-positive"),
        negative: v("color-finance-negative"),
        neutral: v("color-finance-neutral"),
        reserve: v("color-finance-reserve"),
        "reserve-bg": v("color-finance-reserve-bg"),
        unfunded: v("color-finance-unfunded"),
        "unfunded-bg": v("color-finance-unfunded-bg"),
        transit: v("color-finance-transit"),
        "transit-bg": v("color-finance-transit-bg"),
        pending: v("color-finance-pending"),
        "pending-bg": v("color-finance-pending-bg"),
        confidential: v("color-finance-confidential"),
        "confidential-bg": v("color-finance-confidential-bg"),
        historical: v("color-finance-historical"),
        "historical-bg": v("color-finance-historical-bg"),
      },
    },
    spacing: {
      0: "0", px: "1px", 1: v("space-1"), 2: v("space-2"), 3: v("space-3"), 4: v("space-4"), 5: v("space-5"),
      6: v("space-6"), 8: v("space-8"), 10: v("space-10"), 12: v("space-12"),
      control: v("control-height"), "control-sm": v("control-height-sm"), touch: v("touch-target"), sidebar: v("sidebar-width"),
    },
    borderRadius: { none: "0", sm: v("radius-sm"), md: v("radius-md"), lg: v("radius-lg"), full: v("radius-full") },
    boxShadow: { none: "none", sm: v("shadow-sm"), md: v("shadow-md"), lg: v("shadow-lg") },
    fontFamily: { sans: v("font-sans"), mono: v("font-mono") },
    fontSize: {
      xs: [v("text-xs"), v("leading-normal")], sm: [v("text-sm"), v("leading-normal")], base: [v("text-base"), v("leading-normal")],
      lg: [v("text-lg"), v("leading-tight")], xl: [v("text-xl"), v("leading-tight")], "2xl": [v("text-2xl"), v("leading-tight")], kpi: [v("text-kpi"), v("leading-tight")],
    },
    fontWeight: { regular: v("weight-regular"), medium: v("weight-medium"), semibold: v("weight-semibold") },
    zIndex: { 0: "0", nav: v("z-nav"), overlay: v("z-overlay"), dialog: v("z-dialog"), toast: v("z-toast") },
    extend: { maxWidth: { content: v("content-max") }, transitionDuration: { fast: v("duration-fast"), base: v("duration-base") } },
  },
  plugins: [],
};

export default config;
