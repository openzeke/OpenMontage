---
name: heygen
description: |
  Retired alias. Load `heygen-avatar-v3` and use OpenMontage's governed
  `heygen_video` adapter for explicitly approved avatar or image-presenter video.
metadata:
  openmontage:
    status: retired-alias
---

# HeyGen (Retired Alias)

Do not call HeyGen endpoints or provider tools directly from this skill.

Load **`heygen-avatar-v3`** and execute through the registered `heygen_video`
adapter. That adapter enforces complete inputs, paid-call approval,
unmetered-cost acknowledgement, redirect denial, non-retryable submission
handling, trusted bounded downloads, and state-preserving receipts.

HeyGen is available only for avatar or image-presenter speech video. For a
generic video brief, use `create-video` and `video_selector`; do not substitute
HeyGen automatically.