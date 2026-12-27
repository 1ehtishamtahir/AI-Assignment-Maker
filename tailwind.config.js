/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-sans)", "system-ui", "sans-serif"],
        serif: ["var(--font-serif)", "Georgia", "serif"],
        mono: ["var(--font-mono)", "ui-monospace", "monospace"],
      },
      colors: {
        canvas: "#F6F5F1",
        paper: "#FFFFFF",
        ink: {
          DEFAULT: "#14171F",
          muted: "#525866",
          subtle: "#7B8190",
        },
        rail: {
          DEFAULT: "#13161B",
          hover: "#1D222B",
          border: "#252B36",
        },
        accent: {
          DEFAULT: "#254EDB",
          hover: "#1D3FB5",
          soft: "#EEF2FF",
        },
        line: "#E4E2DA",
      },
    },
  },
  plugins: [],
};
