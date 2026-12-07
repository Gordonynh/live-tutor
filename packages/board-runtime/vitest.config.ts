import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { defineConfig } from 'vitest/config';

// @mathjax/mathjax-newcm-font is installed next to @mathjax/src (its dependency); see src/typeset.ts.
const mathjaxSrc = dirname(createRequire(import.meta.url).resolve('@mathjax/src/package.json'));
export const mathjaxFontAlias = {
  find: /^@mathjax\/mathjax-newcm-font\/js\//,
  replacement: resolve(mathjaxSrc, '../mathjax-newcm-font/mjs') + '/',
};

export default defineConfig({
  resolve: { alias: [mathjaxFontAlias] },
  test: {
    environment: 'node', // per-file override: `// @vitest-environment jsdom`
    include: ['src/**/*.test.ts', 'test/**/*.test.ts'],
  },
});
