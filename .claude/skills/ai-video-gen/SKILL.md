---
name: ai-video-gen
description: |
  Route an AI-video request to a current OpenMontage provider. Use for generic
  text/image/reference video briefs and provider comparison. Provider-specific
  paid calls must follow their dedicated skill and must never be silently substituted.
metadata:
  openmontage:
    layer: routing
---

# AI Video Generation Routing

Use `video_selector` for generic video briefs. Provider discovery and scoring live
in code; do not copy provider API payloads into an agent workflow.

## Current provider boundaries

| Provider path | Intended work | Governing skill |
|---|---|---|
| `seedance_video`, `kling_video`, `minimax_video`, `veo_video` via fal.ai | Generic cinematic text/image video | model/provider-specific local skills |
| `kling_official_video` | Explicit Kling direct API work | `kling-official` |
| `gemini_omni_video` | Conversational or iterative video editing | `gemini-omni` |
| `muapi_video` | Explicit MuAPI model request | MuAPI tool contract and paid approval fields |
| `heygen_video` | Avatar or image-presenter speech video only | `heygen-avatar-v3` |

HeyGen is not a generic multi-model gateway in OpenMontage. Never route Veo,
Sora, Runway, Kling, or Seedance through `heygen_video`.

For explicit Kling direct-API work, load `.agents/skills/kling-official/SKILL.md`
and require `KLING_API_KEY` before calling `kling_official_video` or its sibling
Kling tools. Never copy the credential into prompts, logs, or artifacts.

## Routing rules

1. Preserve explicit provider intent.
2. For generic requests, call `video_selector` and inspect the selected provider,
   alternatives, expected runtime, and known cost estimate before execution.
3. A complete explicit HeyGen or MuAPI request is non-substitutable. If unavailable
   or invalid, fail closed instead of selecting another provider.
4. Never automatically retry a paid submission whose acceptance state is unknown.
5. Keep paid approval, provider estimate, authorized amount, and actual reported
   spend separate. Unknown is not zero.
6. Require a concrete output path and validate the generated media before use.

## Prompting handoff

Use `skills/creative/video-gen-prompting.md` for general prompt structure, then
load the selected provider's Layer 3 skill for exact constraints. Do not infer
provider-specific structured fields from prose when the provider requires them.
