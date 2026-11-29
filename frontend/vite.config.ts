import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    // PWA instalable (F-15). El SW precachea solo el cascarón estático; /api/* es network-only (datos en vivo).
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["icon.svg", "apple-touch-icon.png"],
      manifest: {
        id: "/",
        name: "Elo — El agente que administra tu belo",
        short_name: "Elo",
        description: "Elo es el agente que administra tu belo: junta lo que cobras, propone cómo repartirlo y tú decides.",
        lang: "es",
        // La app instalada abre directo en el panel: la landing es para quien llega por la web.
        start_url: "/#/panel",
        scope: "/",
        display: "standalone",
        orientation: "portrait",
        theme_color: "#121A2B",
        background_color: "#F6F5F1",
        icons: [
          { src: "pwa-192x192.png", sizes: "192x192", type: "image/png", purpose: "any" },
          { src: "pwa-512x512.png", sizes: "512x512", type: "image/png", purpose: "any" },
          { src: "pwa-maskable-512x512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
        ],
      },
      workbox: {
        globPatterns: ["**/*.{js,css,html,svg,png,webmanifest}"],
        navigateFallback: "/index.html",
        navigateFallbackDenylist: [/^\/api\//],
        cleanupOutdatedCaches: true,
        runtimeCaching: [
          { urlPattern: ({ url }) => url.pathname.startsWith("/api/"), handler: "NetworkOnly" },
          {
            urlPattern: ({ url }) => url.origin === "https://fonts.googleapis.com",
            handler: "StaleWhileRevalidate",
            options: { cacheName: "google-fonts-css" },
          },
          {
            urlPattern: ({ url }) => url.origin === "https://fonts.gstatic.com",
            handler: "CacheFirst",
            options: {
              cacheName: "google-fonts-files",
              expiration: { maxEntries: 20, maxAgeSeconds: 60 * 60 * 24 * 365 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
        ],
      },
      // El móvil prueba contra el dev server por el túnel: el SW también debe existir en dev.
      devOptions: { enabled: true, navigateFallbackAllowlist: [/^\/$/] },
    }),
  ],
  server: {
    host: true,
    port: 5173,
    // Túnel de pruebas (cloudflared quick tunnel) para abrir la app desde el móvil.
    allowedHosts: [".trycloudflare.com"],
    proxy: {
      "/api": {
        // Otro backend para pruebas en paralelo: API_PROXY_TARGET=http://127.0.0.1:8010.
        target: process.env.API_PROXY_TARGET ?? "http://127.0.0.1:8000",
        // El backend en dev solo admite Origin localhost:5173 (anti-CSRF). Por el túnel el navegador manda
        // Origin https://*.trycloudflare.com: solo en este proxy de pruebas lo reescribimos a localhost.
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyReq, req) => {
            const origin = req.headers.origin;
            if (origin && /^https:\/\/[a-z0-9-]+\.trycloudflare\.com$/.test(origin))
              proxyReq.setHeader("origin", "http://localhost:5173");
          });
        },
      },
    },
  },
});
