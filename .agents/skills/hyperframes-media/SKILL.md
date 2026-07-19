---
name: hyperframes-media
description: Audio and media assets for HyperFrames compositions through one shared engine: approved ElevenLabs or local Kokoro TTS, approved Lyria or local MusicGen BGM, bundled SFX, Whisper transcription, background removal, and captions. HeyGen audio routes are disabled.
---

# HyperFrames Media

Create voiceover, BGM, SFX, transcription, captions, and background-removal
assets for a HyperFrames composition. For placement and animation, use
`hyperframes-core`.

## Shared audio engine

Use the neutral request/receipt boundary; do not hand-roll provider calls:

```bash
node <MEDIA_DIR>/scripts/audio.mjs \
  --request ./audio_request.json \
  --hyperframes . \
  --out ./audio_meta.json
```

- Request: `{ provider?, paid_call_approved?, voice?, lang?, speed?, lines: [{ id, text, sfx?: [names] }], bgm: { mode?, prompt? } }`
- Receipt: `{ tts_provider, voice_id, bgm, bgm_pending, voices, sfx, total_duration_s }`
- `--only tts,bgm,sfx` runs a subset and merges it into an existing receipt.
- BGM generation is detached; run `scripts/wait-bgm.mjs` before assembly.

## Active provider routes

| Capability | Active route |
| --- | --- |
| TTS | ElevenLabs after explicit paid-call approval, otherwise local Kokoro |
| BGM | Lyria after explicit paid-call approval, otherwise local MusicGen |
| SFX | bundled 21-file library under `assets/sfx/` |

HeyGen TTS and audio-library retrieval are unavailable. Do not authenticate to
HeyGen, invoke the retired one-shot script, or bypass this boundary with direct
HTTP, SDK, or MCP calls. An explicit HeyGen-audio request must be reported as
unsupported rather than silently substituted.

## Routing

| Task | Read |
| --- | --- |
| TTS providers, voices, timestamps | `references/tts.md` |
| Local BGM generation | `references/bgm.md` |
| Bundled SFX | `references/sfx.md` |
| Provider dependencies | `references/requirements.md` |
| Whisper transcription | `references/transcribe.md` |
| Background removal | `references/remove-background.md` |
| TTS to captions | `references/tts-to-captions.md` |
| Caption authoring | `references/captions/authoring.md` |

## Non-negotiable rules

- Require explicit approval immediately before any paid ElevenLabs or Lyria call.
- Pin a provider when the user requests one; never silently substitute a paid provider.
- Use the shared engine and keep `audio_meta.json` as the auditable handoff.
- Always pass an explicit Whisper model to transcription.
- Treat generated caption HTML as output; change the reusable caption skin or workflow inputs instead.