# picomatch security patches

GHSA-fc5q-39xc-vjpf affects every published picomatch release through 4.0.7;
the advisory currently has no patched release. Updating a parent dependency
does not eliminate the issue.

Both installed major versions are patched through pnpm's `patchedDependencies`.
The patch extends picomatch's existing risky-repeated-extglob literal fallback
to bodies containing non-literal glob syntax, empty alternatives, or overlapping
literal prefixes. This prevents patterns such as `+(*)`, `+(*a)`, `+(*a|b)`,
and `+(foo|foofoo)` from compiling nested or ambiguous unbounded quantifiers.
Ordinary globs and repeated non-empty, prefix-free literal alternatives such as
`+(foo|bar)` retain their behavior. As a conservative mitigation, complex
repeated extglobs are matched literally, including some safe patterns such as
`+([ab])` and `+(*(a)|*(b))`.
Case-insensitive repeated alternatives containing non-ASCII characters also use
the literal fallback to prevent ambiguity introduced by Unicode case folding.
This protection also applies when `maxExtglobRecursion: false` is set.

Run `node --test scripts/test-picomatch-security.mjs` after installation to check
both actual dependency paths, bounded attack cases, and file discovery.
Version-only security scanners may continue to report the original versions:
the fix is in the checked-in patches, not an upstream release. Do not suppress
the advisory globally. Remove these patches once compatible upstream releases
fix the advisory and the regression tests pass against them.

The production frontend Docker build must copy this directory before
`pnpm fetch`, since the lockfile references the patch files.
