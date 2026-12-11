/**
 * Build config for the Sprinter PWA.
 *
 * - The app is served same-origin with the API (decision D4), so there is no CORS and no
 *   absolute API URL anywhere in the bundle.
 * - Nothing secret is ever read here: no `VITE_*` variables are used at all. The device token is
 *   typed into the app's settings at runtime and stored on the phone only.
 * - The production HTML carries a strict Content-Security-Policy (no inline scripts or styles,
 *   no third-party origins). The dev server's hot-reload needs an inline script, so the meta
 *   tag is added at build time only. The server should send the same policy as a header and add
 *   `frame-ancestors 'none'`, which a meta tag cannot express.
 */
import { readFileSync } from 'node:fs';
import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';
import { VitePWA } from 'vite-plugin-pwa';

const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as {
  version: string;
};

export const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "worker-src 'self'",
  "manifest-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join('; ');

function contentSecurityPolicyMeta(): Plugin {
  return {
    name: 'sprinter-csp-meta',
    apply: 'build',
    transformIndexHtml: {
      order: 'post',
      handler: (html) =>
        html.replace(
          '<meta charset="UTF-8" />',
          `<meta charset="UTF-8" />\n    <meta http-equiv="Content-Security-Policy" content="${CONTENT_SECURITY_POLICY}" />`,
        ),
    },
  };
}

export default defineConfig({
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  plugins: [
    react(),
    contentSecurityPolicyMeta(),
    VitePWA({
      // 'prompt': a new version never reloads the page by itself (that could happen mid-run in
      // live mode); the app shows an "update available" button instead.
      registerType: 'prompt',
      // Registration happens from our own module (no injected inline script).
      injectRegister: false,
      strategies: 'generateSW',
      manifest: {
        name: 'Sprinter',
        short_name: 'Sprinter',
        description: 'Tight train and metro connections, shown as bets. Not NS information.',
        lang: 'en',
        start_url: '/',
        scope: '/',
        display: 'standalone',
        orientation: 'portrait',
        background_color: '#000000',
        theme_color: '#000000',
        icons: [
          { src: 'icons/icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'icons/icon-512.png', sizes: '512x512', type: 'image/png' },
          {
            src: 'icons/icon-maskable-512.png',
            sizes: '512x512',
            type: 'image/png',
            purpose: 'maskable',
          },
        ],
      },
      workbox: {
        // The app shell (including the engine worker) is precached, so search works offline.
        globPatterns: ['**/*.{js,css,html,png,svg,webmanifest}'],
        navigateFallback: 'index.html',
        // Live data is never cached by the service worker; timetable data is cached by the app
        // itself (with SHA-256 checks), see src/data/loader.ts.
        navigateFallbackDenylist: [/^\/api\//, /^\/data\//],
        cleanupOutdatedCaches: true,
        runtimeCaching: [],
      },
      devOptions: { enabled: false },
    }),
  ],
  worker: { format: 'es' },
  build: {
    outDir: 'dist',
    target: 'es2022',
    sourcemap: false,
  },
  server: {
    // Local development against `uv run` on the API: same-origin through the dev proxy.
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/data': 'http://127.0.0.1:8000',
    },
  },
});
