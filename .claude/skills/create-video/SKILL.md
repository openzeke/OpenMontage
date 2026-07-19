---
name: create-video
description: |
  Plan and execute a video brief through current OpenMontage selectors and
  provider tools. Use for end-to-end video creation, not for direct provider HTTP calls.
metadata:
  openmontage:
    layer: orchestration
---

# Create Video

Translate the user's brief into explicit shots, choose an appropriate current
provider, generate, validate, and assemble the result. Do not call undocumented
or legacy provider endpoints directly.

## Workflow

1. Confirm format, duration, aspect ratio, required dialogue/audio, visual
   references, and output path.
2. Use `video_selector` for a generic generation brief.
3. If the user explicitly requests a provider, load that provider's skill and
   preserve its governance constraints.
4. For HeyGen, load `heygen-avatar-v3`. HeyGen supports avatar/image presenter
   videos only and requires complete visual/audio inputs plus explicit paid and
   unmetered-cost acknowledgement.
5. Review paid-call intent before execution. Do not retry or substitute a paid
   provider when the request is explicit or submission state is unknown.
6. Validate every generated media artifact before including it in a montage.
7. Use the composition tools for sequencing, titles, audio mixing, and final export.

## Output discipline

- Write generated clips under the project directory.
- Preserve existing outputs until a staged replacement passes validation.
- Report provider, job state, selected tool, known cost information, and final
  artifact path without exposing credentials, provider bodies, or signed URLs.
