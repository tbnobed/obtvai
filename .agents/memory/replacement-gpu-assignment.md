---
name: Replacement GPU assignment
description: Bind workload roles to GPU UUIDs rather than host index numbers.
---

Assign the replacement H100 and RTX workers by GPU UUID, not numeric index alone.

**Why:** During actual container verification, the H100 appeared at host index 2 but CUDA index 0 inside the test container. Numeric assignments could put the large language model on a smaller RTX card.

**How to apply:** Discover UUIDs on the current host, bind each service explicitly to its intended GPU, and verify the device name and available VRAM inside each service before enabling work.
