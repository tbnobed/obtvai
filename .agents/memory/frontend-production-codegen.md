---
name: Frontend production codegen
description: Clean production builds must run code generation with compatible tooling.
---

Validate dependency upgrades with the real frontend Docker build, not just TypeScript against previously generated files.

**Why:** The newer Orval generator rejected the local training OpenAPI reference by default, needed a newer Node runtime for `Map.groupBy`, and generated code using iterable Headers. It also could not infer the query library version in the production build context.

**How to apply:** Explicitly allow only the intended local OpenAPI file, use a supported Node runtime, set the generator to React Query v5, and include the DOM iterable type library. Verify a rebuilt image; do not infer deployment from a successful candidate build.
