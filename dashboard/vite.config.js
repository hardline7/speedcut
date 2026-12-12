import { defineConfig } from "vite";

export default defineConfig({
  base: "/static/",
  build: {
    outDir: "static",
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: new URL("./index.html", import.meta.url).pathname,
        openfilmAssistant: new URL("./openfilm-assistant.html", import.meta.url).pathname,
      },
    },
  },
});
