import { defineConfig } from 'vitest/config';
export default defineConfig({ test: { environment: 'node', include: ['renderer/**/*.test.ts', 'contracts/**/*.test.ts'] } });
