import { defineConfig } from '@playwright/test';

// Uses the locally installed Google Chrome (no browser download).
// LT_E2E_BASE_URL points the tests at a web server that is already running somewhere else (a second
// stack on other ports); nothing is started then. Default: the dev server on 5273, started if needed.
const BASE_URL = (process.env.LT_E2E_BASE_URL ?? 'http://127.0.0.1:5273').replace(/\/$/, '');

export default defineConfig({
  testDir: './e2e',
  // the fake-microphone clips are generated locally (macOS say), not committed: fixtures/audio/README.md
  // keepRoles: the role bindings chosen in the settings page are snapshotted and put back after the run
  globalSetup: ['./test/ensureAudio.ts', './test/keepRoles.ts'],
  timeout: 30_000,
  workers: 1,
  reporter: [['list']],
  outputDir: './e2e/.results',
  // one baseline per name, checked in next to the specs
  snapshotPathTemplate: '{testDir}/__screenshots__/{arg}{ext}',
  // thin strokes moving a few pixels must fail: allow only a handful of differing pixels
  expect: { toHaveScreenshot: { maxDiffPixels: 200 } },
  use: {
    baseURL: BASE_URL,
    channel: 'chrome',
    // Without this flag AudioContext.currentTime stays frozen in automated Chrome on this machine
    // and the player falls back to the wall clock; with it the real audio scheduling path runs
    // (decoded MP3s on the audible clock), just without sound coming out of the speakers.
    launchOptions: { args: ['--disable-audio-output'] },
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
  },
  webServer: process.env.LT_E2E_BASE_URL
    ? undefined
    : {
        // --bypass-lock: another Vite for this project (a second port) must not block the tests
        command: 'pnpm exec vite --bypass-lock',
        url: BASE_URL,
        reuseExistingServer: true,
        timeout: 60_000,
      },
});
