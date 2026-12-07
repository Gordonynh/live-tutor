// The font package is a dependency of @mathjax/src, not of this package; the bundler alias in
// vitest.config.ts / apps/web/vite.config.ts points at it. These imports only run for side effects.
declare module '@mathjax/mathjax-newcm-font/js/svg/dynamic/*';
