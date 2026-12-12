// Global setup for vitest and Playwright: make sure the uplink test clips exist on this machine.
// They are synthetic speech generated locally with macOS `say` and are not in the repository (Apple's
// licence does not allow redistributing the voices' output; fixtures/audio/README.md). Without macOS
// say nothing is generated and the tests that need the clips skip themselves.
//
// The returned teardown removes the fake-microphone WAVs the e2e specs write to the temp directory
// (`lt-e2e-*.wav`: fixture speech padded with silence, the tests' own input, never lesson audio).
import { spawnSync } from 'node:child_process';
import { readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

export default function ensureAudio(): () => void {
  const root = resolve(import.meta.dirname, '../../..');
  const r = spawnSync('bash', ['scripts/py', 'python', 'fixtures/audio/make_fixtures.py', '--ensure'], { cwd: root, stdio: 'inherit' });
  if (r.status !== 0) console.warn('[fixtures/audio] make_fixtures.py --ensure failed; clip-based tests may skip or fail');
  return () => {
    try {
      for (const f of readdirSync(tmpdir())) if (/^lt-e2e-.*\.wav$/.test(f)) rmSync(join(tmpdir(), f), { force: true });
    } catch {
      /* the temp directory is not ours to worry about beyond our own files */
    }
  };
}
