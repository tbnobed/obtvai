---
name: Torch stack pinning
description: Why torch, torchvision, and torchaudio must be pinned together in worker requirements
---
Rule: pin the entire Torch stack, verifying upstream wheel metadata rather than assuming matching version numbers exist. Compiled torchvision/torchaudio releases must match Torch's ABI and CUDA family.

**Why:** compiled torchaudio/torchvision releases use an exact Torch ABI. An unpinned member can drift on rebuild and fail with undefined symbols. Newer torchaudio releases removed compiled extensions: torchaudio 2.11.1 explicitly supports torch>=2.11, so requiring an identically numbered torchaudio release is no longer valid.

**How to apply:** check `requires_dist`, Python requirements, actual CUDA wheel availability, and the TorchCodec compatibility table before selecting pins. Preserve the CUDA index URL when regenerating requirements: uv compile does not emit it without `--emit-index-url`. Audit normalized public versions as well as CUDA-suffixed versions; pip-audit can silently skip the latter as absent from PyPI.
