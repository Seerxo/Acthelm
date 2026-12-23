import path from "path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// The development server only (`npm run dev`). The Desk that ships is built by build.mjs.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  server: { proxy: Object.fromEntries(["/desk", "/agents", "/tasks", "/company", "/dispatch", "/control", "/approvals"]
    .map(p => [p, "http://localhost:8765"])) },
})
