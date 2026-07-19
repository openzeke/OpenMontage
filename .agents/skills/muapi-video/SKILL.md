---
name: muapi-video
description: Use when an OpenMontage request explicitly selects MuAPI video generation. Covers commissioned muapi-cli 0.2.7 readiness, approval and cost gates, private input staging, bounded execution, and validated atomic publication.
version: 1.0.0
author: OpenMontage
license: MIT
metadata:
  hermes:
    tags: [video-generation, muapi, paid-provider, openmontage]
    related_skills: []
---

# MuAPI Video Generation

## Scope

OpenMontage integrates MuAPI through `tools/video/muapi_video.py` and the official `muapi-cli` 0.2.7. Use this skill only for an explicit MuAPI request. Do not substitute MuAPI for another provider or substitute another provider for an explicit MuAPI request.

## Prerequisites

The OpenMontage host requires:

- `MUAPI_API_KEY` injected at runtime from the secrets manager
- The official executable `muapi-cli` version `0.2.7` (`muapi` on `PATH`, or `MUAPI_CLI` set to its absolute path)
- An executable, functional `ffprobe`

Readiness requires both a local version check and a read-only authenticated `muapi account balance --output-json` response with a non-negative numeric balance and non-empty currency. Do not use a generation endpoint as a readiness probe.

## Required Request

A complete request contains:

```python
request = {
    "preferred_provider": "muapi",
    "model": "<explicit MuAPI endpoint slug>",
    "prompt": "<non-empty video prompt>",
    "provider_inputs": {},
    "duration": 5,
    "aspect_ratio": "16:9",
    "output_path": "projects/example/assets/video/clip.mp4",
    "paid_call_approved": True,
    "expected_cost_usd": 0.42,
    "timeout_seconds": 600,
}
```

Contract:

- `preferred_provider` must be `muapi` when routing through `video_selector`.
- `model` must be an explicit endpoint slug and must not begin with `-`.
- `prompt` must be a non-empty string.
- `provider_inputs` must be a JSON-serializable object.
- `duration` is required and must be an integer from 1 through 600; use the selected endpoint's supported value.
- `aspect_ratio` is required and must be `16:9`, `9:16`, or `1:1`.
- `output_path` must name a supported video file and be absent or an existing regular file—not a directory, symlink, FIFO, or other special object.
- `paid_call_approved` must be exactly `true`.
- `expected_cost_usd` must be a positive finite number; booleans, NaN, and infinity are invalid.
- `timeout_seconds` is required, must be an integer (not a boolean), and must be between 30 and 600.

All local validation and private input staging must succeed before the authenticated readiness check.

## Execution Contract

1. Validate the complete request and output destination locally.
2. Serialize provider inputs plus the prompt, duration, and aspect ratio to a mode-`0600` transient JSON file beside the destination.
3. Check commissioned CLI, authentication, and `ffprobe` readiness.
4. Invoke exactly once:

   ```text
   muapi run <model> --input-file <private-json> --wait --download <private-dir> --output-json
   ```

5. Never place the prompt, signed URLs, provider inputs, or API key in command arguments or returned errors.
6. Never retry. A timeout or ambiguous failure may have created billable remote work, so report it without resubmission.
7. Accept exactly one downloaded video artifact with a supported suffix.
8. Require `ffprobe` to identify a video stream.
9. Atomically replace the requested destination only after validation. Preserve an existing destination on every failure.
10. Delete the private input file and download directory on success and failure.

## Result Handling

A successful `ToolResult` must include:

- `provider: "muapi"`
- the explicit `model`
- the exact `output` and `output_path`
- the validated local format
- the expected cost disclosure
- an opaque validated request ID only when supplied in successful CLI JSON

Never scrape request IDs, URLs, prompts, or secrets from stderr, timeout streams, or exception text. Errors must be generic and sanitized.

## Verification Checklist

- [ ] Explicit MuAPI routing and endpoint slug are present
- [ ] Explicit provider inputs, duration, and aspect ratio are present
- [ ] Paid approval and positive finite expected cost are present
- [ ] Explicit integer `timeout_seconds` is within 30-600
- [ ] Destination is publishable and not a special filesystem object
- [ ] Private input file mode is `0600`
- [ ] Official `muapi-cli` reports version 0.2.7
- [ ] Read-only authentication check passes
- [ ] Exactly one generation invocation occurred and retries are disabled
- [ ] Exactly one downloaded artifact passed `ffprobe` video validation
- [ ] Artifact was atomically published to the requested path
- [ ] Temporary files were removed and no private inputs appeared in errors
