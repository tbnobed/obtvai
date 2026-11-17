// Run after pnpm install: node --test scripts/test-picomatch-security.mjs
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { test } from "node:test";

const frontend = createRequire(
  new URL("../artifacts/frontend/package.json", import.meta.url),
);
const sandbox = createRequire(
  new URL("../artifacts/mockup-sandbox/package.json", import.meta.url),
);
const vite = createRequire(frontend.resolve("vite"));
const fastGlob = createRequire(sandbox.resolve("fast-glob"));
const micromatch = createRequire(fastGlob.resolve("micromatch"));
const paths = [micromatch.resolve("picomatch"), vite.resolve("picomatch")];

for (const path of paths) {
  const require = createRequire(path);
  const picomatch = require(path);
  const { version } = require("./package.json");

  test(`picomatch ${version}: reported attacks finish within a bounded subprocess`, () => {
    const result = spawnSync(
      process.execPath,
      [
        "-e",
        `
          const assert = require('node:assert/strict');
          const pm = require(${JSON.stringify(path)});
          const patterns = [
            '+(*)', '*(*)', '+(*a)', '*(*a)', 'prefix+(*a)suffix',
            '+(a*)b', '+([ab]*)c', '+(+(a))b', '+(*a|b)',
            '*(*a|b)', '+(b|*a)', '+(foo|foofoo)', '*(foo|foofoo)',
            '+(a|)', '*(|a)', '+(a|A)', '+(foo|FOOFOO)', '+(s|ſ)', '+(σ|ς)'
          ];
          for (const options of [
            {}, { capture: true }, { bash: true }, { windows: true },
            { fastpaths: false }, { maxExtglobRecursion: false },
            { nocase: true }, { flags: 'i' }, { flags: 'iu' }
          ]) {
            for (const pattern of patterns) {
              const re = pm.makeRe(pattern, options);
              for (const input of [
                'a'.repeat(10000) + '!',
                'a'.repeat(10000) + '/',
                'prefix' + 'a'.repeat(10000) + 'suffix!',
                'foo'.repeat(4000) + '!',
                's'.repeat(10000) + '!',
                'σ'.repeat(10000) + '!'
              ]) {
                assert.equal(re.test(input), false, pattern);
              }
            }
          }
        `,
      ],
      { timeout: 3000, encoding: "utf8" },
    );
    assert.ifError(result.error);
    assert.equal(result.status, 0, result.stderr);
  });

  test(`picomatch ${version}: unsafe repeated bodies use the literal fallback`, () => {
    for (const pattern of [
      "+(*)", "*(*)", "+(*a)", "*(*a)", "+(*a|b)", "*(*a|b)",
      "+(foo|foofoo)", "+(a|)",
    ]) {
      assert.equal(picomatch.isMatch(pattern, pattern), true);
      assert.equal(picomatch.isMatch("aaaaa", pattern), false);
    }
  });

  test(`picomatch ${version}: common globs and plain extglobs retain behavior`, () => {
    for (const [pattern, match, miss] of [
      ["src/**/*.ts", "src/nested/index.ts", "src/index.js"],
      ["**/*.{ts,tsx}", "src/app.tsx", "src/app.css"],
      ["file-?.[jt]s", "file-a.js", "file-ab.js"],
      ["+(foo)", "foofoo", "bar"],
      ["*(foo)", "foofoo", "bar"],
      ["@(foo|bar)", "bar", "baz"],
      ["+(foo|bar)", "foobar", "baz"],
      ["!(foo).js", "bar.js", "foo.js"],
    ]) {
      assert.equal(picomatch.isMatch(match, pattern), true, pattern);
      assert.equal(picomatch.isMatch(miss, pattern), false, pattern);
    }
  });
}

test("fast-glob and tinyglobby still discover workspace source files", async () => {
  const cwd = new URL("../artifacts/frontend/", import.meta.url);
  const options = { cwd: cwd.pathname };
  assert.ok(sandbox("fast-glob").sync("src/**/*.{ts,tsx}", options).length > 0);
  const { globSync } = vite("tinyglobby");
  assert.ok(globSync("src/**/*.{ts,tsx}", options).length > 0);
});
