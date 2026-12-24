import { defineConfig } from "vite";
import { resolve } from "path";

export default defineConfig({
  envDir: resolve(__dirname, ".."),
  server: {
    port: 5173,
    fs: {
      allow: [resolve(__dirname, "..")],
    },
  },
});
