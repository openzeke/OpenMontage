---
name: acestep
description: Use when generating background music or songs through OpenMontage's private ACE-Step 1.5 HTTP adapter. Covers readiness, supported inputs, instrumental defaults, output verification, and explicit paid-provider policy.
version: 1.0.0
author: OpenMontage
license: MIT
metadata:
  hermes:
    tags: [music, ace-step, audio-generation, openmontage]
    related_skills: []
---

# ACE-Step 1.5 Music Generation

## Overview

OpenMontage integrates ACE-Step through `tools/audio/ace_step_music.py`. The tool is an authenticated HTTP client for a separately hosted private ACE-Step service; it does not run inference on the caller and does not use RunPod.

`music_gen` is the policy selector. It chooses ACE-Step by default. ElevenLabs is a separate, explicit paid route that requires `provider="elevenlabs"` and `paid_call_approved=true`. Suno is disabled by deployment policy.

## When to Use

Use ACE-Step for:

- Instrumental background music for video
- Text-to-music generation from mood, genre, instrument, and pacing descriptions
- Vocal tracks when the user explicitly supplies lyrics and disables instrumental mode
- Seeded iterations against the private ACE-Step service

Do not use this adapter for:

- Sound effects
- Cover/style transfer from reference audio
- Stem extraction
- BPM, key-signature, preset, repaint, lego, or completion controls
- Tracks shorter than 10 seconds

Those operations are not in the adapter contract.

## Readiness Contract

The adapter requires:

```dotenv
ACESTEP_API_URL=
ACESTEP_API_KEY=
```

It also requires an executable `ffprobe` on the OpenMontage host. The service is ready only when its `/health` response reports:

- `code: 200`
- `data.status: "ok"`
- `data.models_initialized: true`
- a non-empty `data.loaded_model`

Use registry status as the source of truth. An environment variable alone does not prove readiness.

```python
from tools.tool_registry import registry

registry.ensure_discovered()
tool = registry.get("ace_step_music")
assert tool is not None
tool.get_status()
```

Completion criterion: status is `available`; otherwise stop and report the service-readiness reason instead of selecting a paid fallback.

## Supported Request

```python
request = {
    "prompt": "warm cinematic ambient score, restrained piano, soft strings",
    "duration_seconds": 60,
    "output_path": "projects/example/assets/music/background_music.mp3",
    "force_instrumental": True,
}
```

Supported fields:

| Field | Required | Contract |
|---|---:|---|
| `prompt` | yes | Non-empty music description |
| `duration_seconds` | yes | 10-600 seconds |
| `output_path` | yes | Explicit `.mp3` path |
| `force_instrumental` | no | Defaults to `true` |
| `lyrics` | no | Used only when instrumental mode is disabled |
| `thinking` | no | Defaults to `false` |
| `seed` | no | Integer seed for repeatable iteration |

For video background music, keep `force_instrumental=true` unless the user explicitly requests vocals. Derive duration from the approved production runtime; do not silently default it.

## Execution Workflow

1. **Load policy.** Use `music_gen` for normal orchestration or `ace_step_music` for an explicit ACE request. Do not select `suno_music`.
2. **Validate first.** Require a non-empty prompt, 10-600 second duration, and explicit `.mp3` destination.
3. **Check readiness.** Confirm registry status is available before generation.
4. **Generate once.** ACE requests have no automatic retries; a timed-out or failed task must be reported, not duplicated.
5. **Verify artifact.** Require `ToolResult.success=true`, the requested path in `artifacts`, and a decoder-valid MP3 at exactly that path.
6. **Review audibly.** Listen for mood, duration, clipping, artifacts, and unwanted vocals before composition.

Example direct invocation:

```python
from tools.audio.ace_step_music import AceStepMusic

result = AceStepMusic().execute(request)
if not result.success:
    raise RuntimeError(result.error)
```

Completion criterion: the result is successful, the artifact exists at the explicit destination, `ffprobe` recognizes an MP3 audio stream, and human review accepts the track.

## Safety and Publication

The adapter:

- Sends bearer credentials only in HTTP headers
- Rejects redirects for generation, polling, and download requests
- Accepts artifact downloads only from the configured ACE-Step origin
- Caps downloads at 100 MiB
- Stages downloads beside the destination
- Decoder-validates MP3 content before atomic replacement
- Preserves an existing destination when validation or publication fails

Never log or include `ACESTEP_API_KEY` in prompts, command arguments, artifacts, or returned errors.

## Provider Policy

If ACE-Step is unavailable:

1. Report ACE-Step unavailable.
2. Do not automatically call ElevenLabs.
3. Offer ElevenLabs only as an explicit paid choice.
4. Require cost disclosure and `paid_call_approved=true` before invoking it.
5. Never offer Suno while policy-disabled.

## Common Pitfalls

1. **Using legacy RunPod instructions.** This adapter uses `ACESTEP_API_URL` and `ACESTEP_API_KEY`, not `RUNPOD_*` variables.
2. **Calling a nonexistent CLI.** Use `tools/audio/ace_step_music.py` through the tool registry; there is no `tools/music_gen.py` command-line interface.
3. **Requesting unsupported controls.** BPM, key, presets, covers, and stems are not implemented.
4. **Generating before destination validation.** Always preflight the explicit `.mp3` path before service work.
5. **Treating availability as fallback permission.** ElevenLabs requires explicit selection and approval even when configured.

## Verification Checklist

- [ ] `ace_step_music` is registry-visible and available
- [ ] `ACESTEP_API_URL` and `ACESTEP_API_KEY` are configured without being printed
- [ ] `ffprobe` is executable
- [ ] Prompt, duration, and explicit `.mp3` output pass validation
- [ ] `force_instrumental=true` for narrated background music
- [ ] Result reports provider `ace_step`, cost `$0`, and the exact artifact path
- [ ] MP3 decoder validation succeeds
- [ ] Human listening review passes
- [ ] No automatic paid fallback occurred
