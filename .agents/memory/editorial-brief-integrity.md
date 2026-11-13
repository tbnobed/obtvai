---
name: Editorial brief integrity
description: Why follow-up complaints must retain user constraints and long cuts must review their full chosen windows.
---

Source media is long form, typically 1 hour or longer.

**Why:** The user explicitly asked to remember: “we are working with long form media, typically 1hr+”.

**How to apply:** Evaluate model and hardware recommendations against full-program review and cross-program context, not just short-clip inference. Shortlisted clips must come from adequate coverage of the source, not substitute for reviewing the program.

Use the existing full-video analysis when creating Studio cuts before treating poor selections as a model or hardware limitation.

**Why:** The user expects full-video analysis to drive Studio. Earlier bad reels were selected from short retrieval snippets and visual-query labels while useful stored transcript, speaker, emotion and scene context was omitted.

**How to apply:** Trace what the selection model actually receives. Distinguish missing analysis from discarded context, and keep source-review coverage independent of requested output duration. Do not claim analysis-data review is a new viewing/listening pass.

Treat prior user instructions as the editorial brief; assistant acknowledgments
and similarity matches are not evidence of compliance.

**Why:** Complaints such as “why are you not giving me a cut with those
parameters?” were searched literally, while a short history window dropped
the original air-year and exclusion requirements. The assistant then
misrepresented spoken-year references and visual matches as verified dates.

**How to apply:** Resolve follow-ups against user instructions, keep explicit
source exclusions as well as named-person exclusions, and use original-air-date
metadata rather than dialogue or appearance. Do not claim to exclude an
unidentified person with certainty.

An omitted model field is not permission to clear an explicit date or
exclusion requirement. Keep explicit constraints independently enforceable.

**Why:** A model returned a null air-year field while retaining a year-specific
objective, silently widening a restricted search to almost the entire library.
Final verification caught the off-year sources; the revision was marked
invalid and the previously verified cut restored without deleting history.

**How to apply:** Preserve explicit user constraints when structured extraction
omits them, validate final source eligibility, and never reinterpret missing
model output as a user-requested relaxation.

Choose long story windows only after exposing their full included transcript
to editorial selection. Do not expand short selected hits into unreviewed
surrounding footage just to reach a runtime.

**Why:** A short assembly was padded to 55 minutes while its generated reply
still described a 15-minute selection. The displayed target disguised the
lack of reviewed content.

**How to apply:** Stop a candidate window before the transcript review budget
is exhausted; persist the measured cut duration and report shortfalls honestly.
Preserve prior revisions when rebuilding so editorial choices remain recoverable.

For spoken reels, pacing must not override complete thoughts or the requested
runtime. Successful cue validation is not evidence of a successful reel.

**Why:** Real-model retries passed cue-reference validation but still produced
an unusably short reel or lost every selection during final verification.
Treating "viral" as a uniform short-clip requirement conflicts with complete
spoken passages.

**How to apply:** Check the measured duration and retained dialogue after all
trimming, sentence-boundary snapping and final verification. Diagnose shortfalls
before calling the reel complete; never repair them by adding unreviewed footage.
Use real-model acceptance checks as well as deterministic validation tests.

Use constrained structured generation for Studio planning and section review,
while retaining independent editorial validation.

**Why:** The self-hosted model returned multiple JSON values despite a
"JSON only" prompt. Object-mode generation fixed syntax but still selected
overlong passages. Restricting section answers to admissible cue-label pairs
prevents these known contract errors without relaxing the editorial checks.

**How to apply:** Keep ordinary prose calls unconstrained. Derive review-label
choices from the exact supplied cue snapshot, respecting sentence boundaries,
chronology, maximum duration and excluded promotional ranges. Fail explicitly
on truncated output or unsupported constrained generation; do not salvage a
partial response, silently downgrade, or save a changed cut after validation fails.

Treat personal testimonials inside promotional breaks as promotional footage,
not automatically as the emotional hook the editor requested.

**Why:** A heartfelt “I found my people” passage was embedded in the program's
church/donation advertisement; its opening picture showed a phone number and
website rather than the intended sermon. Sentence-level appeal filtering missed it.

**How to apply:** Check surrounding promotional evidence and overlapping pictures,
not only the selected words. Retain observable ad signals from scene analysis,
but do not treat guessed people/program names in automated captions as verified
identity. Respect the current resolved brief instead of letting old planner
history narrow it back to a rejected topic.
