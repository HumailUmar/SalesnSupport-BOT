/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Inter"', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'sans-serif'],
      },
      colors: {
        primary: {
          50: '#f2f0fc',
          100: '#e6e2f9',
          200: '#c9c0f1',
          300: '#a89ae7',
          400: '#8a78dd',
          500: '#6d59d1',
          600: '#5843bd',
          700: '#4a3aa7',
          800: '#3c2f89',
          900: '#2f2570',
        },
      },
      boxShadow: {
        soft: '0 1px 2px 0 rgba(15, 15, 40, 0.04), 0 1px 3px 0 rgba(15, 15, 40, 0.06)',
        card: '0 2px 8px -2px rgba(15, 15, 40, 0.08), 0 4px 16px -4px rgba(15, 15, 40, 0.06)',
        elevated: '0 8px 24px -4px rgba(15, 15, 40, 0.12), 0 4px 8px -4px rgba(15, 15, 40, 0.08)',
      },
      backgroundImage: {
        'gradient-brand': 'linear-gradient(135deg, #6d59d1 0%, #4a3aa7 100%)',
      },
    },
  },
  plugins: [],
}
