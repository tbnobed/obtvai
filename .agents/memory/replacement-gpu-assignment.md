---
name: Replacement GPU assignment
description: Bind workload roles to GPU UUIDs rather than host index numbers.
---

Assign the replacement H100 and RTX workers by GPU UUID, not numeric index alone.

**Why:** During actual container verification, the H100 appeared at host index 2 but CUDA index 0 inside the test container. Numeric assignments could put the large language model on a smaller RTX card.

**How to apply:** Discover UUIDs on the current host, bind each service explicitly to its intended GPU, and verify the device name and available VRAM inside each service before enabling work.

Keep hardware migration separate from model upgrades: preserve the models actually configured in production, not repository defaults.

**Why:** Production's text and visual embedding models differ from repository defaults. Substituting defaults during migration would make the existing search index incompatible. A larger H100 does not by itself authorize changing editorial or voice behavior.

**How to apply:** Inspect live non-secret model settings, copy the corresponding checkpoints, verify inference on replacement hardware, and scope model upgrades/reindexing separately.
