#!/usr/bin/env node
// boardLint entry (v0.6, docs/V05-ARCH.md §9.2 WP6-M): lays a compiled lesson out once and prints its problems.
//
//   node scripts/board-lint.mjs lesson.json        # a file
//   node scripts/board-lint.mjs - < lesson.json    # stdin (prep/toolchain.py: the lesson never touches disk)
//
// stdout: one JSON object {lesson, problems: LintProblem[], blocks, pages, ms}; see packages/board-runtime/src/lint.ts.
// Exit code: 0 no problems, 1 problems found, 2 could not lint (bad input, old Node, crash; message on stderr).
//
// The board runtime is TypeScript; it is loaded as is through Node's type stripping (Node >= 22.18 / 23.6)
// with two resolve rules the bundler gives the browser build: extensionless relative imports get ".ts", and
// the MathJax font package is found next to @mathjax/src (the alias in packages/board-runtime/vitest.config.ts).
import { readFileSync } from 'node:fs';
import * as nodeModule from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const runtime = resolve(here, '../packages/board-runtime');

function fail(msg) {
  process.stderr.write(`board-lint: ${msg}\n`);
  process.exit(2);
}

if (typeof nodeModule.registerHooks !== 'function') fail(`Node ${process.version} has no module.registerHooks (need >= 22.18)`);

const req = nodeModule.createRequire(resolve(runtime, 'package.json'));
const fontDir = pathToFileURL(resolve(dirname(req.resolve('@mathjax/src/package.json')), '../mathjax-newcm-font/mjs') + '/').href;
const FONT = /^@mathjax\/mathjax-newcm-font\/js\/(.*)$/;

nodeModule.registerHooks({
  resolve(spec, ctx, next) {
    const font = FONT.exec(spec);
    if (font) return next(fontDir + font[1], ctx);
    try {
      return next(spec, ctx);
    } catch (e) {
      if (/^\.\.?\//.test(spec) && !/\.[cm]?[jt]s$/.test(spec)) return next(`${spec}.ts`, ctx);
      throw e;
    }
  },
});

const arg = process.argv[2];
if (!arg) fail('usage: board-lint.mjs <lesson.json | ->');

let lesson;
try {
  lesson = JSON.parse(readFileSync(arg === '-' ? 0 : arg, 'utf8'));
} catch (e) {
  fail(`cannot read the lesson (${e instanceof Error ? e.name : 'error'})`);
}
if (!lesson || !Array.isArray(lesson.stanzas) || !Array.isArray(lesson.qas)) fail('not a lesson (no stanzas / qas)');

try {
  const t0 = performance.now();
  const { boardLint } = await import(pathToFileURL(resolve(runtime, 'src/lint.ts')).href);
  const report = boardLint(lesson);
  report.ms = Math.round(performance.now() - t0);
  process.stdout.write(JSON.stringify(report) + '\n');
  process.exitCode = report.problems.length ? 1 : 0;
} catch (e) {
  fail(`crashed (${e instanceof Error ? `${e.name}: ${e.message}` : 'error'})`);
}
