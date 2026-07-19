---
name: heygen-avatar-v3
description: |
  Generate an explicitly approved HeyGen avatar or image-presenter video through
  OpenMontage's documented v3 adapter. Use only when the caller deliberately
  selects HeyGen and supplies a complete visual source, audio source, and output path.
allowed-tools:
  - heygen_video
metadata:
  openmontage:
    provider: heygen
    contract: v3-avatar-video
---

# HeyGen Avatar Video v3

HeyGen is an **avatar/image presenter provider** in OpenMontage. It is not a
Veo, Sora, Runway, Kling, or Seedance gateway.

## API contract

The adapter uses exactly these authenticated endpoints:

- `POST /v3/videos`
- `GET /v3/videos/{video_id}`

Call `heygen_video`; do not construct direct HTTP requests in an agent workflow.
The adapter disables redirects on authenticated requests, validates the returned
artifact URL, streams into a bounded staging file, verifies it with `ffprobe`,
and publishes it atomically.

## Required request intent

Every request must include:

- exactly one visual source: `avatar_id`, `reference_image_url`,
  `reference_image_path`, or `image_asset_id`;
- exactly one audio source: `script`, `audio_url`, or `audio_asset_id`;
- `voice_id` when an image presenter uses `script`;
- an explicit regular-file `output_path`;
- `paid_call_approved=true`;
- `unmetered_cost_acknowledged=true`.

OpenMontage cannot quote, cap, or reconcile HeyGen charges through this adapter.
It reports estimated and actual provider cost as unknown. Do not pass
`expected_cost_usd`; review the account dashboard before approving the call.

## Paid-call safety

- Never retry a create request automatically.
- Never substitute another provider for an explicit HeyGen request.
- If submission times out or returns a 5xx response, treat submission state as
  **unknown** and do not resubmit.
- If polling fails after a `video_id` is returned, preserve the ID and resume
  status inspection; do not create a second job.
- Provider bodies, signed URLs, scripts, identifiers, and credentials must not
  appear in errors or logs.

## Result states

A successful result records `submission_state=accepted`, `job_state=completed`,
`retry_safe=false`, and `actual_cost_usd=null`. Failures after acceptance retain
the `video_id` and an explicit job state so an operator can inspect the existing
job without paying for a duplicate.
