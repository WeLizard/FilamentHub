import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { rm } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { localeParts } from './scripts/locale-parts';
import { browserChunk, diagramParserParts } from './scripts/diagram-chunks';

// https://vite.dev/config/
const proxyTarget = process.env.VITE_PROXY_TARGET || 'http://localhost:8000';
const unreferencedPublicSourceMedia = [
  'catalog-presets.png',
  'orcaslicer-win-main.png',
  'presets-sync.png',
  'step-download-orca.JPG',
];

// public/assets/ is served as immutable for a year, so the scripts that draw
// spools and rods get a new address whenever their contents change.
const materialAssetsVersion = ['material-profiles.js', 'material-engine.js', 'renderer.js', 'manifest.json']
  .reduce((hash, fileName) => hash.update(
    readFileSync(fileURLToPath(new URL(`./public/assets/materials/${fileName}`, import.meta.url))),
  ), createHash('sha256'))
  .digest('hex')
  .slice(0, 12);

export default defineConfig({
  define: { __MATERIAL_ASSETS_VERSION__: JSON.stringify(materialAssetsVersion) },
  plugins: [
    localeParts(),
    diagramParserParts(),
    react(),
    tailwindcss(),
    {
      name: 'exclude-unreferenced-public-source-media',
      apply: 'build',
      async closeBundle() {
        await Promise.all(unreferencedPublicSourceMedia.map((fileName) => rm(
          fileURLToPath(new URL(`./dist/download-media/${fileName}`, import.meta.url)),
          { force: true },
        )));
      },
    },
  ],
  esbuild: {
    drop: process.env.NODE_ENV === 'production' ? ['console', 'debugger'] : [],
  },
  build: {
    rollupOptions: {
      output: {
        onlyExplicitManualChunks: true,
        manualChunks: browserChunk,
      },
    },
  },
  server: {
    port: 3000,
    host: '0.0.0.0', // Слушать на всех интерфейсах (IPv4 и IPv6)
    watch: process.env.CHOKIDAR_USEPOLLING === 'true'
      ? { usePolling: true, interval: 1200, ignored: ['**/.tmp/**', '**/coverage/**'] }
      : undefined,
    proxy: {
      '/api': {
        target: proxyTarget,
        changeOrigin: true,
        ws: true,
        timeout: 180000, // 3 минуты для длительных операций (миграции)
      },
      '/uploads': {
        target: proxyTarget,
        changeOrigin: true,
        timeout: 180000,
      },
      '/wiki_content': {
        target: proxyTarget,
        changeOrigin: true,
      },
      '^/qr/[A-Za-z0-9_-]{3,100}/?$': {
        target: proxyTarget,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/qr\//, '/api/v1/qr/').replace(/\/$/, ''),
      },
    },
  },
});

