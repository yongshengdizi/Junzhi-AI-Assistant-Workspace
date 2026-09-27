/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#0b0f1a",
        panel: "rgba(20,26,40,0.55)",
        glow: "#5b8cff",
      },
      boxShadow: {
        glass: "0 8px 32px rgba(0,0,0,0.35)",
        glow: "0 0 24px rgba(91,140,255,0.45)",
      },
      backdropBlur: {
        glass: "14px",
      },
      keyframes: {
        floaty: {
          "0%,100%": { transform: "translateY(0px)" },
          "50%": { transform: "translateY(-8px)" },
        },
        pulseGlow: {
          "0%,100%": { opacity: "0.6", transform: "scale(1)" },
          "50%": { opacity: "1", transform: "scale(1.06)" },
        },
        nod: {
          "0%,100%": { transform: "rotate(0deg)" },
          "30%": { transform: "rotate(6deg)" },
          "60%": { transform: "rotate(-4deg)" },
        },
        shake: {
          "0%,100%": { transform: "translateX(0)" },
          "25%": { transform: "translateX(-6px)" },
          "75%": { transform: "translateX(6px)" },
        },
      },
      animation: {
        floaty: "floaty 4s ease-in-out infinite",
        pulseGlow: "pulseGlow 2.4s ease-in-out infinite",
        nod: "nod 0.8s ease-in-out",
        shake: "shake 0.5s ease-in-out",
      },
    },
  },
  plugins: [],
};
