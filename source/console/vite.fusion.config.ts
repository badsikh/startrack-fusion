import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({
  base: "/fusion/",
  plugins: [react()],
  define: {
    VITE_API_BASE_URL: JSON.stringify(""),
    TOKEN: JSON.stringify(""),
    MOBILE: false,
  },
  build: { outDir: "dist-fusion", rollupOptions: { input: "fusion.html" } },
});
