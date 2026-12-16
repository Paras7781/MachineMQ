/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        navy: {
          950: "#0B192C",
          900: "#102542",
          800: "#1E3A5F",
          700: "#284B78",
          600: "#335F96",
        },
      },
      fontFamily: {
        sans: ["'Segoe UI'", "Roboto", "system-ui", "-apple-system", "sans-serif"],
        mono: ["'Cascadia Code'", "'Consolas'", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};

