---
name: Low-evidence people rule
description: User-defined rule for the Low-evidence people maintenance job (sections, exclusions, sharpness measure).
---
Rule (user-defined 2026-12-02): unnamed, exactly one video, under 60 s speaking.
Faces section: best face-crop sharpness under a threshold chosen per dry run (default 100).
Voice-only section: no face at all. Each section has its own count, Apply and Undo. Archive only.
Never list: confirmed, held, waiting in "Same person?", or edited by hand.

**Why:** the old quality_score rule had no asset-count check and its genericness discount never
applied (face mean never stored), so it listed people seen in up to 19 videos. Genericness barely
separates junk from named people; Laplacian sharpness does (confirmed faces ≈900 median).

**How to apply:** keep the user's wording as the contract; the Unidentified "low-evidence hidden"
toggle still uses the old quality_score and was NOT changed — ask before aligning it.
Sharpness reads ~11k thumbnails over SMB (~17 s first run; cached per API process).
