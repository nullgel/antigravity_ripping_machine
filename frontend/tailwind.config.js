import colors from 'tailwindcss/colors.js';

/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        slate: {
          ...colors.zinc,
          850: '#1e1e22',
        },
        brand: {
          50: '#f4f4f5',
          100: '#e4e4e7',
          400: '#34d399',
          500: '#10b981',
          600: '#059669',
          700: '#047857',
          900: '#064e3b',
        },
        brown: {
          50: '#fbf7f4',
          100: '#f5ebe4',
          200: '#ebd6c7',
          300: '#dcb8a0',
          400: '#c59473',
          500: '#a76f4c',
          600: '#8f5638',
          700: '#75432b',
          800: '#603624',
          900: '#4e2d1f',
          950: '#2c160e',
        },
        surface: {
          700: '#3f3f46',
          750: '#333338',
          800: '#27272a',
          850: '#1e1e22',
          900: '#17171a',
          925: '#101013',
          950: '#0f0f11',
          975: '#08080a',
        }
      }
    },
  },
  plugins: [],
}
