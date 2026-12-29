import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { localeParts } from './scripts/locale-parts';

export default defineConfig({
  plugins: [react(), localeParts()],
  // Some tests compare the site with the server's own files next door.
  server: { fs: { allow: ['..'] } },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/tests/setup.ts'],
    pool: 'forks',
    maxWorkers: 2,
  },
});
