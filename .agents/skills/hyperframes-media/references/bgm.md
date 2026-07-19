# Background music

HyperFrames generates one local music bed per composition:

1. Lyria only after explicit paid-call approval and when a Google key and `google-genai` are configured.
2. MusicGen local fallback otherwise.

HeyGen catalog retrieval is unavailable. An explicit `bgm.mode: retrieve`
request is skipped; it must not authenticate, download, or silently become a
paid request. Use `mode: generate` (or auto) for local generation and `mode:
none` when no bed is wanted.

Generation is detached and writes `bgm_pending: true`. Run
`scripts/wait-bgm.mjs` before assembly; failed or absent BGM never blocks voice
or SFX output. Prompt with concrete mood, instrumentation, energy arc, tempo,
and exclusions rather than generic adjectives.